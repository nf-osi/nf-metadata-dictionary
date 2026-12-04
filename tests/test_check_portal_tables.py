"""Comparison logic of utils/check_portal_tables.py, against synthetic column models.

No Synapse access needed: the live comparison runs in sync-portal-tables.yml.
"""

import importlib.util
from pathlib import Path

import pytest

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


def test_table_linked_classes_live_in_portal_files():
    """main-ci's portal-tables check and the sync on merge both trigger on
    modules/Template/Portal*.yaml, so a table-linked class anywhere else would change
    production with neither of them running."""
    import yaml

    outside = [
        f"{path.name}: {name}"
        for path in sorted(CHECK.TEMPLATE_DIR.glob("*.yaml"))
        if not path.name.startswith("Portal")
        for name, cls in ((yaml.safe_load(path.read_text()) or {}).get("classes") or {}).items()
        if CHECK._annotation_value(cls, "synapse_table_id")
    ]
    assert not outside, f"move these classes to a modules/Template/Portal*.yaml file: {outside}"


# Row-size estimate. Expected values follow Synapse's TableModelUtils.calculateMaxSizeForType
# and ColumnTypeListMappings.calculateMaxSize (release 614.0).

def test_column_bytes_matches_synapse_estimate():
    assert CHECK.column_bytes(_col("s", "STRING", 50)) == 200  # 4 bytes per char
    assert CHECK.column_bytes(_col("l", "LINK", 50)) == 200
    assert CHECK.column_bytes(_col("i", "INTEGER")) == 20
    assert CHECK.column_bytes(_col("e", "ENTITYID")) == 44
    assert CHECK.column_bytes(_col("t", "LARGETEXT")) == 2133
    assert CHECK.column_bytes(_col("m", "MEDIUMTEXT")) == 421
    # Small lists cost what they hold; big ones are capped at 421.
    assert CHECK.column_bytes(_col("a", "STRING_LIST", 10, 5)) == 200
    assert CHECK.column_bytes(_col("b", "STRING_LIST", 50, 10)) == 421
    assert CHECK.column_bytes(_col("c", "ENTITYID_LIST", None, 5)) == 220  # 44 chars x 1 byte


def test_unknown_column_type_is_an_error():
    with pytest.raises(ValueError):
        CHECK.column_bytes(_col("x", "NOT_A_TYPE"))


def test_apply_spec_resizes_and_retypes_backed_columns_only():
    attributes = {
        "title": _spec(length=500),
        "catalog": _spec(multivalued=True, items=3, length=50),
        "tags": _spec(length=40),  # list column, single-valued spec
        "notes": _spec(length=100),  # LARGETEXT keeps its type
    }
    columns = [
        _col("title", "STRING", 80),
        _col("catalog", "STRING", 50),
        _col("tags", "STRING_LIST", 20, 5),
        _col("notes", "LARGETEXT"),
        _col("id", "ENTITYID"),
    ]
    projected = {c["name"]: c for c in CHECK.apply_spec(attributes, columns)}
    assert projected["title"]["maximumSize"] == 500
    assert (projected["catalog"]["columnType"], projected["catalog"]["maximumListLength"]) == ("STRING_LIST", 3)
    assert (projected["tags"]["columnType"], projected["tags"]["maximumSize"]) == ("STRING", 40)
    assert projected["notes"] == columns[3]
    assert projected["id"] == columns[4]
    assert columns[0]["maximumSize"] == 80  # input not mutated


def test_row_size_flags_a_spec_over_the_limit():
    columns = [_col(f"c{i}", "STRING", 100) for i in range(150)]  # 60,000 bytes
    within = CHECK.check_row_size({}, columns)
    assert (within["current"], within["over_limit"], within["near_limit"]) == (60000, False, True)
    at_edge = CHECK.check_row_size({"c0": _spec(length=1000)}, columns)  # +3,600
    assert (at_edge["with_spec"], at_edge["over_limit"]) == (63600, False)
    over = CHECK.check_row_size({"c0": _spec(length=1000), "c1": _spec(length=1000)}, columns)
    assert over["with_spec"] == 67200 and over["over_limit"]


def test_report_and_exit_signal_for_row_size():
    row = {"current": 1000, "with_spec": 70000, "limit": 64000, "over_limit": True, "near_limit": False}
    report, problems = CHECK.render([{
        "class": "C", "table_id": "syn1", "mismatches": [], "schema_only": [], "row_size": row,
    }])
    assert problems == 1
    assert "row-size limit for syn1 (C)" in report
    assert "70,000 bytes with the spec applied" in report
