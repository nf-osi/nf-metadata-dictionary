"""Behavior of utils/compile_synonym_set.py on small synthetic schemas."""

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


def test_short_canonical_value_stays_reachable_from_its_aliases():
    # Files are annotated "csv", so searching the long form has to reach "csv".
    rules = _rules(_schema(Format={"csv": {"aliases": ["comma separated values"]}}))
    assert rules == ["csv, comma separated values"]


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
        Sex={"Unknown": {"aliases": ["Not Known", "U"]}},
        Genotype={"Unknown": {"aliases": ["not known", "Unknown/Not Stated"]}},
    ))
    assert rules == ["unknown, not known, unknown not stated"]


def test_resource_identity_matches_issue_902():
    synonym_set, _ = compile_synonym_set(_schema())
    assert synonym_set["organizationName"] == "org.synapse.nf"
    assert synonym_set["name"] == "all-synonyms"
    assert synonym_set["definition"] == {"type": "synonym_graph", "synonyms": []}
