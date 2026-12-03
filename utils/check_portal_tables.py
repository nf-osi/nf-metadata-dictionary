#!/usr/bin/env python3
"""Compare the Portal* class specs with the column definitions of their Synapse tables.

Each class in modules/Template that carries `annotations.synapse_table_id` is
checked against that table's columns:

- list-ness: `multivalued` vs a *_LIST column type
- list size: `maximum_cardinality` vs the column's `maximumListLength`
- string size: `annotations.maxLength` vs the column's `maximumSize`
  (per item for list columns)
- row size: Synapse's estimate of the table's maximum row size, both now and
  with the spec applied to every column, against Synapse's 64,000-byte limit

The model is the spec. A mismatch means the table needs updating to match it;
utils/sync_portal_tables.py does that (see .github/workflows/sync-portal-tables.yml).
The exception is a spec whose row size is over the limit: Synapse would reject
those column changes, so the spec itself has to shrink. Attributes with no
column and no size constraints are schema-only fields and are reported for
information only.

This script only reads. Reads modules/ directly, so it needs no build. Needs
SYNAPSE_AUTH_TOKEN (or a ~/.synapseConfig) with read access to the tables.

Exit codes: 0 = in sync, 1 = mismatches found or spec over the row-size limit,
2 = error.
"""

import argparse
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = REPO_ROOT / "modules" / "Template"

# Synapse's row-size estimate, which it checks against ROW_LIMIT_BYTES whenever a
# table's columns change. This mirrors TableModelUtils.calculateMaxSizeForType,
# ColumnTypeListMappings.calculateMaxSize and ColumnConstants in
# Sage-Bionetworks/Synapse-Repository-Services at release 614.0.
ROW_LIMIT_BYTES = 64000
ROW_WARNING_FRACTION = 0.9
_LONG_CHARS = 20  # len(str(-2**63)), also the byte size of integers, dates and IDs
# Types with a fixed size, in bytes.
FIXED_COLUMN_BYTES = {
    "BOOLEAN": 5,  # "FALSE"
    "INTEGER": _LONG_CHARS,
    "DATE": _LONG_CHARS,
    "SUBMISSIONID": _LONG_CHARS,
    "EVALUATIONID": _LONG_CHARS,
    "FILEHANDLEID": _LONG_CHARS,
    "USERID": _LONG_CHARS,
    "DOUBLE": 23,  # len(str(-Double.MAX_VALUE)) in Java
    "ENTITYID": 3 + _LONG_CHARS + 1 + _LONG_CHARS,  # syn<id>.<version>
    "MEDIUMTEXT": 64000 // 152,  # row limit / MySQL max columns
    "LARGETEXT": 64000 // 30,  # row limit / large-text columns allowed per row
    "JSON": 64000 // 30,
}
# List types: (default characters per item, bytes per character). STRING and LINK
# columns cost 4 bytes per character of maximumSize.
LIST_ITEM_SIZES = {
    "STRING_LIST": (1000, 4),
    "INTEGER_LIST": (_LONG_CHARS, 1),
    "DATE_LIST": (_LONG_CHARS, 1),
    "USERID_LIST": (_LONG_CHARS, 1),
    "BOOLEAN_LIST": (5, 1),
    "ENTITYID_LIST": (3 + _LONG_CHARS + 1 + _LONG_CHARS, 1),
}
# Synapse counts each list column for at most this much (row limit / MySQL max columns).
LIST_COLUMN_CAP_BYTES = 64000 // 152
LIST_TOTAL_CHARS = 100_000  # used to derive a list length when none is set


def _annotation_value(defn, tag):
    """An annotation's value, whether written as `tag: v` or `tag: {tag:, value: v}`."""
    value = ((defn or {}).get("annotations") or {}).get(tag)
    if isinstance(value, dict):
        value = value.get("value")
    return value


def load_specs(template_dir=TEMPLATE_DIR):
    """class name -> {"table_id": ..., "attributes": {name: spec}} for classes linked to a table."""
    specs = {}
    for path in sorted(Path(template_dir).glob("*.yaml")):
        classes = (yaml.safe_load(path.read_text()) or {}).get("classes") or {}
        for cls_name, cls_def in classes.items():
            table_id = _annotation_value(cls_def, "synapse_table_id")
            if not table_id:
                continue
            attributes = {}
            for attr, attr_def in ((cls_def or {}).get("attributes") or {}).items():
                attr_def = attr_def or {}
                max_length = _annotation_value(attr_def, "maxLength")
                attributes[attr] = {
                    "multivalued": bool(attr_def.get("multivalued")),
                    "maximum_cardinality": attr_def.get("maximum_cardinality"),
                    "maxLength": int(max_length) if max_length is not None else None,
                }
            specs[cls_name] = {"table_id": str(table_id), "attributes": attributes}
    return specs


def compare(attributes, columns):
    """Compare one class's attribute specs with its table's column models.

    Returns (mismatches, schema_only). Each mismatch is a dict with the attribute,
    the property, the spec value, the table value and a short note.
    """
    by_name = {c["name"]: c for c in columns}
    mismatches, schema_only = [], []

    def add(attr, prop, spec, table, note):
        mismatches.append({"attribute": attr, "property": prop, "spec": spec, "table": table, "note": note})

    for attr, spec in sorted(attributes.items()):
        column = by_name.get(attr)
        if column is None:
            if spec["maxLength"] is not None or spec["maximum_cardinality"] is not None:
                add(attr, "column", "present", "missing", "spec sets size limits but the table has no such column")
            else:
                schema_only.append(attr)
            continue

        col_type = column.get("columnType", "")
        is_list = col_type.endswith("_LIST")
        if spec["multivalued"] != is_list:
            add(attr, "list", "list" if spec["multivalued"] else "single value", col_type,
                "spec and column disagree on whether this is a list")
            # Size comparisons are meaningless until the type agrees.
            continue

        if is_list:
            table_items = column.get("maximumListLength")
            if spec["maximum_cardinality"] != table_items:
                add(attr, "maximum_cardinality / maximumListLength", spec["maximum_cardinality"], table_items,
                    _direction(spec["maximum_cardinality"], table_items, "items"))

        table_size = column.get("maximumSize")
        if table_size is not None and spec["maxLength"] != table_size:
            add(attr, "maxLength / maximumSize", spec["maxLength"], table_size,
                _direction(spec["maxLength"], table_size, "chars"))

    return mismatches, schema_only


def column_bytes(column):
    """Synapse's estimate of the most bytes one value of this column can take."""
    col_type = column.get("columnType")
    size = column.get("maximumSize")
    if col_type in ("STRING", "LINK"):
        return 4 * size
    if col_type in FIXED_COLUMN_BYTES:
        return FIXED_COLUMN_BYTES[col_type]
    if col_type in LIST_ITEM_SIZES:
        default_chars, bytes_per_char = LIST_ITEM_SIZES[col_type]
        chars = size if size is not None else default_chars
        items = column.get("maximumListLength") or LIST_TOTAL_CHARS // chars
        return min(bytes_per_char * chars * items, LIST_COLUMN_CAP_BYTES)
    raise ValueError(f"No row-size rule for column type {col_type!r} ({column.get('name')})")


def row_bytes(columns):
    """Synapse's estimate of a table's maximum row size, in bytes."""
    return sum(column_bytes(c) for c in columns)


def apply_spec(attributes, columns):
    """The table's columns as they would be once every mismatch is fixed in the table.

    Each column backed by an attribute takes the attribute's list-ness, maxLength and
    maximum_cardinality. Text columns without a size (LARGETEXT, MEDIUMTEXT) and
    columns with no attribute are unchanged.
    """
    projected = []
    for column in columns:
        spec = attributes.get(column["name"])
        col_type = column.get("columnType", "")
        if spec is None or col_type not in ("STRING", "STRING_LIST", "LINK"):
            projected.append(column)
            continue
        column = dict(column)
        if spec["multivalued"] and col_type != "STRING_LIST":
            column["columnType"] = "STRING_LIST"
        elif not spec["multivalued"] and col_type == "STRING_LIST":
            column["columnType"] = "STRING"
            column["maximumListLength"] = None
        if spec["maxLength"] is not None:
            column["maximumSize"] = spec["maxLength"]
        if spec["multivalued"]:
            column["maximumListLength"] = spec["maximum_cardinality"]
        projected.append(column)
    return projected


def check_row_size(attributes, columns):
    """Row sizes now and with the spec applied, and whether the spec fits Synapse's limit."""
    current = row_bytes(columns)
    with_spec = row_bytes(apply_spec(attributes, columns))
    return {
        "current": current,
        "with_spec": with_spec,
        "limit": ROW_LIMIT_BYTES,
        "over_limit": with_spec > ROW_LIMIT_BYTES,
        "near_limit": ROW_WARNING_FRACTION * ROW_LIMIT_BYTES < with_spec <= ROW_LIMIT_BYTES,
    }


def _direction(spec, table, unit):
    if spec is None:
        return "spec has no limit for this column"
    if table is None:
        return "column has no limit"
    if spec > table:
        return f"table is too small: values that pass the schema can be rejected by the table (widen the column to {spec} {unit})"
    return f"table is larger than the spec (set it to {spec} {unit} to match)"


def fetch_columns(syn, table_id):
    entity = syn.restGET(f"/entity/{table_id}")
    columns = syn.restGET(f"/entity/{table_id}/column")["results"]
    return entity, columns


def render(results):
    """Markdown report for a list of per-class results."""
    over = [r for r in results if r["row_size"]["over_limit"]]
    mismatches = sum(len(r["mismatches"]) for r in results)
    lines = []
    if over:
        lines.append(f"❌ **The spec is over Synapse's {ROW_LIMIT_BYTES:,}-byte row-size limit for "
                     + ", ".join(f"{r['table_id']} ({r['class']})" for r in over)
                     + ".** Synapse would reject those column changes, so the model has to change "
                     "first: lower `maxLength` or `maximum_cardinality` on that class's string "
                     "attributes.")
        lines.append("")
    if mismatches:
        lines.append(f"Found {mismatches} mismatch(es) between the Portal* specs in `modules/Template/` "
                     "and their production Synapse tables. The model is the spec: update each table "
                     "column below to match it.")
    else:
        lines.append("All Portal* specs match their production Synapse tables.")
    lines.append("")
    for r in results:
        header = f"### {r['class']} → [{r['table_id']}](https://www.synapse.org/Synapse:{r['table_id']})"
        if r.get("table_name"):
            header += f" – {r['table_name']}"
        if r.get("table_type"):
            header += f" ({r['table_type']})"
        lines.append(header)
        lines.append("")
        if r.get("table_type") == "MaterializedView":
            lines.append("_This is a materialized view: its column sizes come from its defining query "
                         "and source tables, so make the change there._")
            lines.append("")
        if r["mismatches"]:
            lines.append("| Column | Property | Spec | Table | Note |")
            lines.append("|---|---|---|---|---|")
            for m in r["mismatches"]:
                lines.append(f"| `{m['attribute']}` | {m['property']} | {_cell(m['spec'])} | "
                             f"{_cell(m['table'])} | {m['note']} |")
        else:
            lines.append("✅ In sync.")
        lines.append("")
        lines.append(_row_size_line(r["row_size"]))
        if r["schema_only"]:
            lines.append("")
            lines.append("Schema-only attributes (no column, no size limits; informational): "
                         + ", ".join(f"`{a}`" for a in r["schema_only"]))
        lines.append("")
    return "\n".join(lines), mismatches + len(over)


def _row_size_line(row):
    pct = 100 * row["with_spec"] / row["limit"]
    sizes = (f"{row['current']:,} bytes now, {row['with_spec']:,} bytes with the spec applied "
             f"({pct:.0f}% of the {row['limit']:,}-byte limit)")
    if row["over_limit"]:
        return f"❌ Row size (Synapse's estimate): {sizes}. Synapse would reject the column changes."
    if row["near_limit"]:
        return f"⚠️ Row size (Synapse's estimate): {sizes}. Close to the limit."
    return f"Row size (Synapse's estimate): {sizes}."


def _cell(value):
    return "—" if value is None else f"`{value}`"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, help="write the markdown report here as well as stdout")
    args = parser.parse_args(argv)

    specs = load_specs()
    if not specs:
        print("No classes in modules/Template carry a synapse_table_id annotation.", file=sys.stderr)
        return 2

    try:
        import synapseclient

        syn = synapseclient.Synapse(silent=True)
        syn.login(silent=True)  # SYNAPSE_AUTH_TOKEN or ~/.synapseConfig
        results = []
        for cls_name, spec in sorted(specs.items()):
            entity, columns = fetch_columns(syn, spec["table_id"])
            mismatches, schema_only = compare(spec["attributes"], columns)
            results.append({
                "class": cls_name,
                "table_id": spec["table_id"],
                "table_name": entity.get("name"),
                "table_type": entity.get("concreteType", "").rsplit(".", 1)[-1],
                "mismatches": mismatches,
                "schema_only": schema_only,
                "row_size": check_row_size(spec["attributes"], columns),
            })
    except Exception as exc:  # network, auth or permission failure: not a mismatch
        print(f"Error reading Synapse tables: {exc}", file=sys.stderr)
        return 2

    report, problems = render(results)
    print(report)
    if args.output:
        args.output.write_text(report + "\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
