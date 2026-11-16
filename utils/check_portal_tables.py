#!/usr/bin/env python3
"""Compare the Portal* class specs with the column definitions of their Synapse tables.

Each class in modules/Template that carries `annotations.synapse_table_id` is
checked against that table's columns:

- list-ness: `multivalued` vs a *_LIST column type
- list size: `maximum_cardinality` vs the column's `maximumListLength`
- string size: `annotations.maxLength` vs the column's `maximumSize`
  (per item for list columns)

The model is the spec. A mismatch means the table needs updating to match it
(see .github/workflows/check-portal-tables.yml, which files a ticket for that).
Attributes with no column and no size constraints are schema-only fields and are
reported for information only.

Reads modules/ directly, so it needs no build. Needs SYNAPSE_AUTH_TOKEN (or a
~/.synapseConfig) with read access to the tables.

Exit codes: 0 = in sync, 1 = mismatches found, 2 = error.
"""

import argparse
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = REPO_ROOT / "modules" / "Template"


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
    total = sum(len(r["mismatches"]) for r in results)
    lines = []
    if total:
        lines.append(f"Found {total} mismatch(es) between the Portal* specs in `modules/Template/` "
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
        if r["schema_only"]:
            lines.append("")
            lines.append("Schema-only attributes (no column, no size limits; informational): "
                         + ", ".join(f"`{a}`" for a in r["schema_only"]))
        lines.append("")
    return "\n".join(lines), total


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
            })
    except Exception as exc:  # network, auth or permission failure: not a mismatch
        print(f"Error reading Synapse tables: {exc}", file=sys.stderr)
        return 2

    report, total = render(results)
    print(report)
    if args.output:
        args.output.write_text(report + "\n")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
