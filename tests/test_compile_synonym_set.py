"""Behavior of utils/compile_synonym_set.py on small synthetic schemas."""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "utils"))

from compile_synonym_set import compile_synonym_set


def _schema(**enums):
    return {
        "enums": {
            name: {"permissible_values": values} for name, values in enums.items()
        }
    }


def _rules(schema):
    synonym_set, _ = compile_synonym_set(schema)
    return synonym_set["definition"]["synonyms"]


def test_drops_aliases_the_analyzer_already_equates():
    rules = _rules(_schema(Assay={
        "next-generation sequencing": {
            "aliases": ["next generation sequencing", "Next-Generation Sequencing", "NGS"]
        },
    }))
    assert rules == ["ngs => ngs, next generation sequencing"]


def test_long_aliases_are_equivalent_and_lowercased():
    rules = _rules(_schema(Tumor={
        "Malignant Peripheral Nerve Sheath Tumor": {"aliases": ["Malignant Schwannoma"]},
    }))
    assert rules == ["malignant peripheral nerve sheath tumor, malignant schwannoma"]


def test_short_value_is_reached_from_its_aliases_but_does_not_expand():
    # Files are annotated "tsv", so every alias must reach "tsv"; but searching
    # the short token "tsv" must not pull in every "tab delimited" hit.
    rules = _rules(_schema(Format={"tsv": {"aliases": ["tab-delimited", "tab separated values", "tab"]}}))
    assert rules == [
        "tab delimited, tab separated values => tab delimited, tab separated values, tsv",
        "tab => tab, tab delimited, tab separated values, tsv",
    ]


def test_punctuation_in_labels_cannot_break_rule_syntax():
    rules = _rules(_schema(Organ={"lymph node": {"aliases": ["Lymph Node, NOS"]}}))
    assert rules == ["lymph node, lymph node nos"]


def test_underscore_stays_inside_a_token():
    rules = _rules(_schema(Assay={"rna_seq": {"aliases": ["RNA seq", "rna-seq data"]}}))
    assert rules == ["rna_seq, rna seq, rna seq data"]


def test_alias_that_is_another_value_or_ambiguous_is_skipped_and_reported():
    synonym_set, skipped = compile_synonym_set(_schema(
        Data={"image": {"aliases": ["immunofluorescence", "picture"]}},
        Assay={
            "immunofluorescence": {},
            "schwannoma": {"aliases": ["acoustic neuroma"]},
            "vestibular schwannoma": {"aliases": ["acoustic neuroma"]},
        },
    ))
    assert synonym_set["definition"]["synonyms"] == ["image, picture"]
    assert {(term, alias) for term, alias, _ in skipped} == {
        ("image", "immunofluorescence"),
        ("schwannoma", "acoustic neuroma"),
        ("vestibular schwannoma", "acoustic neuroma"),
    }


def test_same_value_in_several_enums_yields_one_rule():
    rules = _rules(_schema(
        Sex={"Unknown": {"aliases": ["Not Known", "Unknown/Not Stated"]}},
        Genotype={"Unknown": {"aliases": ["not known", "unknown not stated"]}},
    ))
    assert rules == ["unknown, not known, unknown not stated"]


def test_alias_not_every_same_named_value_lists_is_skipped_and_reported():
    # License UNKNOWN and Sex Unknown are one search term but different concepts;
    # an alias only License lists would leak into every file with Sex = Unknown,
    # even though Sex lists no aliases at all.
    synonym_set, skipped = compile_synonym_set(_schema(
        License={"UNKNOWN": {"aliases": ["other-open"]}},
        Sex={"Unknown": {}},
    ))
    assert synonym_set["definition"]["synonyms"] == []
    assert [(term, alias) for term, alias, _ in skipped] == [("unknown", "other open")]


def test_common_two_letter_alias_does_not_expand_queries():
    # "is" is the DUO code for institution-specific restriction, and a word in
    # nearly every sentence-like query.
    rules = _rules(_schema(Duo={"institution specific restriction": {"aliases": ["IS", "ISR"]}}))
    assert rules == ["isr => isr, institution specific restriction"]


def test_resource_identity_matches_issue_902():
    synonym_set, _ = compile_synonym_set(_schema())
    assert synonym_set["organizationName"] == "org.synapse.nf"
    # Check the rule Synapse actually enforces, not a literal: a fixed string is how the
    # hyphenated name passed CI in the first place (see Belinda's review on #1101).
    assert re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", synonym_set["name"]), synonym_set["name"]
    assert synonym_set["name"] == "all_synonyms"
    assert synonym_set["definition"] == {"type": "synonym_graph", "synonyms": []}
