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
  - values in several enums share the term but not all of them list the alias,
    so it may name one of those concepts and not the others (License "UNKNOWN"
    lists "other-open"; Sex "Unknown" does not);
  - the alias is shorter than MIN_ALIAS_LEN, which would expand common words
    ("is", "us") in every query.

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

MIN_ALIAS_LEN = 3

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


def collect_aliases(schema: dict) -> tuple[dict[str, list[tuple[str, set[str]]]], set[str]]:
    """Group each analyzed permissible value's aliases by the enum that lists them.

    Returns (listings, all_terms), where listings[term] holds one (enum, aliases)
    pair per value with that analyzed form, even when it lists no aliases. Values
    with the same analyzed form in different enums (e.g. "Unknown") are one
    search term.
    """
    listings = defaultdict(list)
    all_terms = set()
    for enum_name, enum in (schema.get("enums") or {}).items():
        for value, spec in ((enum or {}).get("permissible_values") or {}).items():
            term = analyze(value)
            if not term:
                continue
            all_terms.add(term)
            aliases = {analyze(a) for a in (spec or {}).get("aliases") or []} - {"", term}
            listings[term].append((enum_name, aliases))
    return listings, all_terms


def filter_aliases(
    listings: dict[str, list[tuple[str, set[str]]]], all_terms: set[str]
) -> tuple[dict[str, list[str]], list[tuple[str, str, str]]]:
    """Drop aliases that would merge concepts or expand noise. Returns (kept, skipped)."""
    owners = defaultdict(set)
    for term, pairs in listings.items():
        for _, aliases in pairs:
            for alias in aliases:
                owners[alias].add(term)

    kept, skipped = {}, []
    for term in sorted(listings):
        good = []
        for alias in sorted(set().union(*(aliases for _, aliases in listings[term]))):
            missing_from = sorted(enum for enum, aliases in listings[term] if alias not in aliases)
            if alias in all_terms:
                reason = "is itself a permissible value"
            elif len(owners[alias]) > 1:
                reason = "is an alias of " + ", ".join(sorted(owners[alias]))
            elif missing_from:
                reason = "is not listed by the same value in " + ", ".join(missing_from)
            elif len(alias) < MIN_ALIAS_LEN:
                reason = f"is shorter than {MIN_ALIAS_LEN} characters"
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
    expand to include `term`. Long aliases are equivalent to each other, and to
    `term` when it is long too. A short token, alias or term, is only reached one
    way: "tab delimited" finds files annotated "tsv", but searching "tsv" does not
    pull in every "tab delimited" hit.
    """
    long_aliases = [a for a in aliases if not _is_short(a)]
    if _is_short(term):
        targets = [*long_aliases, term]
        rules = [f"{', '.join(long_aliases)} => {', '.join(targets)}"] if long_aliases else []
    else:
        targets = [term, *long_aliases]
        rules = [", ".join(targets)] if long_aliases else []
    rules += [f"{a} => {a}, {', '.join(targets)}" for a in aliases if _is_short(a)]
    return rules


def compile_synonym_set(schema: dict) -> tuple[dict, list[tuple[str, str, str]]]:
    """Return (synonym_set, skipped) for a loaded LinkML schema dict."""
    listings, all_terms = collect_aliases(schema)
    kept, skipped = filter_aliases(listings, all_terms)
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
