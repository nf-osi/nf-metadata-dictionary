#!/usr/bin/env python3
"""Compile permissible-value aliases from dist/NF.yaml into a Synapse SynonymSet.

The output is a `synonym_graph` SynonymSet (see dev/SYNAPSE_SEARCH.md) that
utils/register-synonyms.py registers to org.synapse.nf.

Every rule term is written the way the search analyzer sees it: split by the
standard tokenizer and lowercased, which is everything that runs before the
synonym filter. Writing terms in that form is what lets us drop aliases the
analyzer already treats as identical to the term ("next generation sequencing"
for "next-generation sequencing"), and it keeps commas and other punctuation in
labels from breaking the rule syntax.

Aliases are left out of the set, and listed in the report, when they would make
search worse rather than better:
  - the alias is itself a different permissible value, so a rule would merge two
    distinct concepts ("immunofluorescence" listed as an alias of "image");
  - the alias belongs to more than one term, so it has no single meaning;
  - the alias is a single character, which would expand every one-letter query.

Usage:
    python utils/compile_synonym_set.py [--schema dist/NF.yaml] [--output dist/NF.synonyms.json]
"""

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import yaml

ORGANIZATION = "org.synapse.nf"
NAME = "all-synonyms"
DESCRIPTION = (
    "Generated from permissible-value aliases in the NF data model by "
    "utils/compile_synonym_set.py. Do not edit by hand; edit `aliases` in modules/."
)

# A single token this short is ambiguous on its own ("bli", "dls", "cdx" also turn
# up inside identifiers), so it gets a keep rule `a => a, b` rather than an
# equivalence: the abbreviation finds the concept and keeps its own literal hits,
# while searching the full term does not drag every "bli" hit back in.
SHORT_TOKEN_MAX_LEN = 3

# Approximates the Unicode word-break rules of the `standard` tokenizer: runs of
# letters/digits/underscores ("rna_seq" stays one token), with an apostrophe or
# period kept when it sits between two of them ("hodgkin's", "3.5"). Everything
# else, hyphens and slashes included, splits.
_TOKEN = re.compile(r"\w+(?:['.]\w+)*")


def analyze(text: str) -> str:
    """Return the space-joined tokens the analyzer produces before synonyms apply."""
    return " ".join(_TOKEN.findall(str(text).lower()))


def collect_aliases(schema: dict) -> tuple[dict[str, set[str]], set[str]]:
    """Map each analyzed permissible value to its analyzed aliases.

    Returns (aliases_by_term, all_terms). Values with the same analyzed form in
    different enums (e.g. "Unknown") are one search term, so their aliases merge.
    """
    aliases_by_term = defaultdict(set)
    all_terms = set()
    for enum in (schema.get("enums") or {}).values():
        for value, spec in ((enum or {}).get("permissible_values") or {}).items():
            term = analyze(value)
            if not term:
                continue
            all_terms.add(term)
            for alias in (spec or {}).get("aliases") or []:
                normalized = analyze(alias)
                if normalized and normalized != term:
                    aliases_by_term[term].add(normalized)
    return aliases_by_term, all_terms


def filter_aliases(
    aliases_by_term: dict[str, set[str]], all_terms: set[str]
) -> tuple[dict[str, list[str]], list[tuple[str, str, str]]]:
    """Drop aliases that would merge concepts or expand noise. Returns (kept, skipped)."""
    owners = defaultdict(set)
    for term, aliases in aliases_by_term.items():
        for alias in aliases:
            owners[alias].add(term)

    kept, skipped = {}, []
    for term in sorted(aliases_by_term):
        good = []
        for alias in sorted(aliases_by_term[term]):
            if alias in all_terms:
                reason = "is itself a permissible value"
            elif len(owners[alias]) > 1:
                reason = "is an alias of " + ", ".join(sorted(owners[alias]))
            elif len(alias) == 1:
                reason = "is a single character"
            else:
                good.append(alias)
                continue
            skipped.append((term, alias, reason))
        if good:
            kept[term] = good
    return kept, skipped


def _is_short(term: str) -> bool:
    return " " not in term and len(term) <= SHORT_TOKEN_MAX_LEN


def build_rules(term: str, aliases: list[str]) -> list[str]:
    """Turn one term and its aliases into synonym_graph rules.

    Indexed annotations carry the permissible value itself, so every alias must
    expand to include `term`. The term always sits in the equivalence group, even
    when it is short ("csv"), so a search for "comma separated values" still finds
    files annotated `csv`. Only short aliases get the one-way keep rule.
    """
    group = [term, *(a for a in aliases if not _is_short(a))]
    rules = [", ".join(group)] if len(group) > 1 else []
    rules += [f"{a} => {a}, {', '.join(group)}" for a in aliases if _is_short(a)]
    return rules


def compile_synonym_set(schema: dict) -> tuple[dict, list[tuple[str, str, str]]]:
    """Return (synonym_set, skipped) for a loaded LinkML schema dict."""
    aliases_by_term, all_terms = collect_aliases(schema)
    kept, skipped = filter_aliases(aliases_by_term, all_terms)
    rules = [rule for term in sorted(kept) for rule in build_rules(term, kept[term])]
    synonym_set = {
        "organizationName": ORGANIZATION,
        "name": NAME,
        "description": DESCRIPTION,
        "definition": {"type": "synonym_graph", "synonyms": rules},
    }
    return synonym_set, skipped


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schema", default="dist/NF.yaml")
    parser.add_argument("--output", default="dist/NF.synonyms.json")
    args = parser.parse_args()

    schema = yaml.safe_load(Path(args.schema).read_text())
    synonym_set, skipped = compile_synonym_set(schema)
    Path(args.output).write_text(json.dumps(synonym_set, indent=2, ensure_ascii=False) + "\n")

    for term, alias, reason in skipped:
        print(f"skipped alias '{alias}' of '{term}': {reason}", file=sys.stderr)
    print(
        f"Wrote {len(synonym_set['definition']['synonyms'])} rules to {args.output} "
        f"({len(skipped)} aliases skipped)"
    )


if __name__ == "__main__":
    main()
