"""Comparison logic of utils/check_portal_tables.py, against synthetic column models.

No Synapse access needed: the live comparison runs in check-portal-tables.yml.
"""

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("check_portal_tables", REPO_ROOT / "utils" / "check_portal_tables.py")
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)


def _spec(multivalued=False, items=None, length=None):
    return {"multivalued": multivalued, "maximum_cardinality": items, "maxLength": length}


def _col(name, column_type, size=None, items=None):
    return {"name": name, "columnType": column_type, "maximumSize": size, "maximumListLength": items}


def test_matching_specs_have_no_mismatches():
    attributes = {
        "title": _spec(length=150),
        "tags": _spec(multivalued=True, items=10, length=50),
        "doi": _spec(),  # LARGETEXT has no maximumSize to compare
    }
    columns = [_col("title", "STRING", 150), _col("tags", "STRING_LIST", 50, 10), _col("doi", "LARGETEXT")]
    assert CHECK.compare(attributes, columns) == ([], [])


def test_size_mismatches_in_both_directions():
    attributes = {"small": _spec(length=50), "big": _spec(multivalued=True, items=5, length=10)}
    columns = [_col("small", "STRING", 30), _col("big", "STRING_LIST", 20, 8)]
    mismatches, _ = CHECK.compare(attributes, columns)
    found = {(m["attribute"], m["property"]): m for m in mismatches}
    assert "too small" in found[("small", "maxLength / maximumSize")]["note"]
    assert "larger than the spec" in found[("big", "maxLength / maximumSize")]["note"]
    assert found[("big", "maximum_cardinality / maximumListLength")]["table"] == 8


def test_list_type_mismatch_skips_size_checks():
    mismatches, _ = CHECK.compare({"catalog": _spec(multivalued=True, length=99)}, [_col("catalog", "STRING", 50)])
    assert [(m["attribute"], m["property"]) for m in mismatches] == [("catalog", "list")]


def test_missing_limit_in_spec_is_a_mismatch():
    mismatches, _ = CHECK.compare({"name": _spec()}, [_col("name", "STRING", 256)])
    assert mismatches[0]["note"] == "spec has no limit for this column"


def test_missing_column():
    attributes = {"limited": _spec(length=20), "schemaOnly": _spec()}
    mismatches, schema_only = CHECK.compare(attributes, [])
    assert [m["attribute"] for m in mismatches] == ["limited"]
    assert schema_only == ["schemaOnly"]


def test_load_specs_reads_table_linked_classes(tmp_path):
    (tmp_path / "A.yaml").write_text("""
classes:
  Linked:
    annotations:
      synapse_table_id: syn123
    attributes:
      tags:
        multivalued: true
        maximum_cardinality: 4
        annotations:
          maxLength:
            tag: maxLength
            value: 12
  Unlinked:
    attributes:
      x: {}
""")
    specs = CHECK.load_specs(tmp_path)
    assert specs == {"Linked": {"table_id": "syn123", "attributes": {"tags": _spec(True, 4, 12)}}}


def test_real_model_links_portal_classes():
    specs = CHECK.load_specs()
    assert {"PortalStudy", "PortalPublication", "PortalDataset"} <= set(specs)
    assert "PortalDatasetCandidate" not in specs
