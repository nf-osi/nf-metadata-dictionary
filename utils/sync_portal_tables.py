#!/usr/bin/env python3
"""Apply the Portal* specs to their production Synapse tables.

Builds on check_portal_tables.py, which compares each class carrying
`annotations.synapse_table_id` with its table. Every difference is sorted into
one of four groups:

- apply: a size change (maximumSize and/or maximumListLength) to an existing
  column whose list-ness already matches the spec. Widening is always safe.
  Narrowing is only applied if every current value in the column fits.
- blocked: a size change that current values would not fit, that would take
  the row over Synapse's 64,000-byte limit, or that is larger than Synapse
  allows. Either the spec or the data has to change first, so these count as
  bugs.
- manual: changes this script does not make. These are switching a column
  between list and single value (how Synapse converts existing values isn't
  verified), a spec attribute with size limits but no column, a column whose
  size the spec doesn't set, and any change to a materialized view (its columns
  come from its defining query).
- failed: changes Synapse rejected when they were applied.

Nothing is written to Synapse without --apply; the plan is only reported, and
the changes that would be applied are listed as pending.

--baseline DIR is the read-only check for pull requests (main-ci.yml). DIR is
modules/Template from the base branch. The plan is made for both specs against
the same live tables, and only blocked or manual items that the baseline
doesn't already have count as problems, so a PR is never failed for a
difference it didn't cause. The pending changes are listed too, since merging
applies them to production.

Outputs written to --out-dir:
  report.md     the comparison from check_portal_tables.py, plus the plan (always)
  applied.md    the changes applied in this run (only if there are any)
  problems.md   blocked, manual, failed and pending changes (only if there are any)
  summary.json  counts for each group, plus "bug": true if anything is blocked or failed
  pr.md         with --baseline: what this change does to the tables (always)

Needs SYNAPSE_AUTH_TOKEN (or a ~/.synapseConfig). Reading needs view access;
--apply needs edit access to the tables.

Exit codes: 0 = nothing left to do, 1 = changes remain (see problems.md),
2 = could not read from Synapse (no outputs), 3 = Synapse rejected a change.
With --baseline: 0 = nothing new is blocked or manual, 1 = something is, 2 as above.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_portal_tables as check  # noqa: E402

STRING_MAX_SIZE = 1000  # ColumnConstants.MAX_ALLOWED_STRING_SIZE
MATERIALIZED_VIEW = "MaterializedView"
MAX_EXAMPLES = 5


# --------------------------------------------------------------------------- plan

def plan_table(attributes, columns, table_type):
    """Sort one table's differences from the spec into changes and manual items.

    A change is {"attribute", "column", "maximumSize", "maximumListLength"}: `column` is
    the current column model, and the other two are the new values (None = unchanged).
    A manual item is {"attribute", "reason"}.
    """
    by_name = {c["name"]: c for c in columns}
    changes, manual = [], []
    for attr, spec in sorted(attributes.items()):
        column = by_name.get(attr)
        if column is None:
            if spec["maxLength"] is not None or spec["maximum_cardinality"] is not None:
                manual.append({"attribute": attr,
                               "reason": "the spec sets size limits but the table has no such column"})
            continue

        col_type = column.get("columnType", "")
        is_list = col_type.endswith("_LIST")
        if spec["multivalued"] != is_list:
            wanted = "a list" if spec["multivalued"] else "a single value"
            manual.append({"attribute": attr,
                           "reason": f"the spec says {wanted} but the column is {col_type}; "
                                     "switching a column between list and single value is not automated"})
            continue

        new_size = new_items = None
        size = column.get("maximumSize")
        if size is not None:
            if spec["maxLength"] is None:
                manual.append({"attribute": attr,
                               "reason": f"the column's maximumSize is {size} but the spec sets no maxLength"})
            elif spec["maxLength"] != size:
                new_size = spec["maxLength"]
        if is_list:
            items = column.get("maximumListLength")
            if spec["maximum_cardinality"] is None:
                if items is not None:
                    manual.append({"attribute": attr,
                                   "reason": f"the column's maximumListLength is {items} but the spec sets "
                                             "no maximum_cardinality"})
            elif spec["maximum_cardinality"] != items:
                new_items = spec["maximum_cardinality"]

        if new_size is None and new_items is None:
            continue
        change = {"attribute": attr, "column": column, "maximumSize": new_size, "maximumListLength": new_items}
        if table_type == MATERIALIZED_VIEW:
            manual.append({"attribute": attr,
                           "reason": f"{describe(change)}: this is a materialized view, so make the change "
                                     "in its defining query or source tables"})
        else:
            changes.append(change)
    return changes, manual


def describe(change):
    """e.g. 'maximumSize 80 → 500, maximumListLength 5 → 8'."""
    parts = []
    for prop in ("maximumSize", "maximumListLength"):
        if change[prop] is not None:
            parts.append(f"{prop} {_fmt(change['column'].get(prop))} → {change[prop]}")
    return ", ".join(parts)


def _fmt(value):
    return "unset" if value is None else str(value)


def narrows(change):
    """True if the change lowers (or sets for the first time) a size limit."""
    for prop in ("maximumSize", "maximumListLength"):
        new, old = change[prop], change["column"].get(prop)
        if new is not None and (old is None or new < old):
            return True
    return False


def conflicts(change, rows):
    """Current values that would not fit the changed column, as [(row_id, why)]."""
    new_size, new_items = change["maximumSize"], change["maximumListLength"]
    found = []
    for row_id, value in rows:
        if value is None:
            continue
        items = value if isinstance(value, list) else [value]
        if new_items is not None and len(items) > new_items:
            found.append((row_id, f"{len(items)} items"))
            continue
        if new_size is not None:
            longest = max((len(str(item)) for item in items), default=0)
            if longest > new_size:
                found.append((row_id, f"{longest} chars"))
    return found


def resized(columns, changes):
    """The column models with the changes applied (for the row-size estimate)."""
    by_id = {c["column"]["id"]: c for c in changes}
    out = []
    for column in columns:
        change = by_id.get(column.get("id"))
        if change:
            column = dict(column)
            for prop in ("maximumSize", "maximumListLength"):
                if change[prop] is not None:
                    column[prop] = change[prop]
        out.append(column)
    return out


# ----------------------------------------------------------------------- Synapse

def fetch_values(syn, table_id, column_name):
    """[(row_id, value)] for every non-null value in one column; list values come back as lists."""
    sql = f'SELECT "{column_name}" FROM {table_id} WHERE "{column_name}" IS NOT NULL'
    return [(row["rowId"], row["values"][0]) for row in syn.tableQuery(sql, resultsAs="rowset")]


def apply_changes(syn, table_id, columns, changes):
    """Create the resized column models and swap them in with one schema-change transaction.

    Works for tables and views (a DatasetCollection is a view). Column models are
    immutable in Synapse, so each change creates a new one with the same name and type.
    """
    replaced = {}
    for change in changes:
        new_model = {k: v for k, v in change["column"].items() if k != "id"}
        for prop in ("maximumSize", "maximumListLength"):
            if change[prop] is not None:
                new_model[prop] = change[prop]
        replaced[change["column"]["id"]] = syn.restPOST("/column", body=json.dumps(new_model))["id"]

    request = {
        "concreteType": "org.sagebionetworks.repo.model.table.TableUpdateTransactionRequest",
        "entityId": table_id,
        "changes": [{
            "concreteType": "org.sagebionetworks.repo.model.table.TableSchemaChangeRequest",
            "entityId": table_id,
            "changes": [{"oldColumnId": old, "newColumnId": new} for old, new in replaced.items()],
            "orderedColumnIds": [replaced.get(c["id"], c["id"]) for c in columns],
        }],
    }
    return syn._waitForAsync(f"/entity/{table_id}/table/transaction/async", request)


def row_label(row_id, table_type):
    """Views are keyed by entity, so their row IDs are Synapse IDs."""
    return f"row {row_id}" if table_type == "TableEntity" else f"syn{row_id}"


def sync_table(syn, cls_name, spec, entity, columns, apply, fetch=None):
    """Plan, check and (with apply) make the changes for one table.

    `fetch(table_id, column)` reads a column's current values; by default fetch_values.
    """
    fetch = fetch or (lambda table, column: fetch_values(syn, table, column))
    table_id = spec["table_id"]
    table_type = entity.get("concreteType", "").rsplit(".", 1)[-1]
    changes, manual = plan_table(spec["attributes"], columns, table_type)

    ready, blocked = [], []
    for change in changes:
        reason = None
        if change["maximumSize"] is not None and change["maximumSize"] > STRING_MAX_SIZE:
            reason = f"Synapse allows at most {STRING_MAX_SIZE} characters per value"
        elif narrows(change):
            bad = conflicts(change, fetch(table_id, change["attribute"]))
            if bad:
                examples = ", ".join(f"{row_label(r, table_type)} ({why})" for r, why in bad[:MAX_EXAMPLES])
                more = f" and {len(bad) - MAX_EXAMPLES} more" if len(bad) > MAX_EXAMPLES else ""
                reason = f"{len(bad)} current value(s) would not fit: {examples}{more}"
        if reason:
            blocked.append(dict(change, reason=reason))
        else:
            ready.append(change)

    if ready:
        size = check.row_bytes(resized(columns, ready))
        if size > check.ROW_LIMIT_BYTES:
            reason = (f"with these changes the row would be {size:,} bytes, over Synapse's "
                      f"{check.ROW_LIMIT_BYTES:,}-byte limit")
            blocked += [dict(c, reason=reason) for c in ready]
            ready = []

    result = {
        "class": cls_name, "table_id": table_id, "table_name": entity.get("name"), "table_type": table_type,
        "applied": [], "pending": [], "blocked": blocked, "manual": manual, "failed": [], "verified": None,
    }
    if not ready:
        return result
    if not apply:
        result["pending"] = ready
        return result

    try:
        apply_changes(syn, table_id, columns, ready)
    except Exception as exc:  # Synapse rejected the change; nothing was applied
        result["failed"] = [dict(c, reason=str(exc)) for c in ready]
        return result
    result["applied"] = ready
    _, new_columns = check.fetch_columns(syn, table_id)
    still_open, _ = plan_table(spec["attributes"], new_columns, table_type)
    result["verified"] = not {c["attribute"] for c in still_open} & {c["attribute"] for c in ready}
    return result


# ------------------------------------------------------------------------ output

def _heading(r):
    return (f"### {r['class']} → [{r['table_id']}](https://www.synapse.org/Synapse:{r['table_id']})"
            + (f" – {r['table_name']}" if r.get("table_name") else ""))


def _change_table(items, with_reason):
    lines = ["| Column | Change |" + (" Why |" if with_reason else ""),
             "|---|---|" + ("---|" if with_reason else "")]
    for c in items:
        row = f"| `{c['attribute']}` | {describe(c)} |"
        if with_reason:
            row += f" {c['reason']} |"
        lines.append(row)
    return lines


def render_applied(results):
    lines = []
    for r in results:
        if not r["applied"]:
            continue
        lines += [_heading(r), ""] + _change_table(r["applied"], with_reason=False) + [""]
        lines.append("✅ Re-read the columns afterwards: they match the spec." if r["verified"] else
                     "⚠️ Re-read the columns afterwards and they still differ from the spec. Check the table.")
        lines.append("")
    return "\n".join(lines)


SECTIONS = [
    ("blocked", "Blocked: the spec can't be applied as it is",
     "Fix the data or change the spec, then re-run the workflow."),
    ("failed", "Synapse rejected the change", "Nothing was applied to this table."),
    ("pending", "Not applied yet",
     "These are safe to apply. They're applied on the next merge that touches the Portal* specs, "
     "or by running the workflow manually with `apply` checked."),
]


def render_problems(results):
    lines = []
    for key, title, hint in SECTIONS:
        tables = [r for r in results if r[key]]
        if not tables:
            continue
        lines += [f"## {title}", "", hint, ""]
        for r in tables:
            lines += [_heading(r), ""] + _change_table(r[key], with_reason=key != "pending") + [""]
    tables = [r for r in results if r["manual"]]
    if tables:
        lines += ["## Needs a manual change", "", "Not automated; change the table or the spec by hand.", ""]
        for r in tables:
            lines += [_heading(r), "", "| Column | Why |", "|---|---|"]
            lines += [f"| `{m['attribute']}` | {m['reason']} |" for m in r["manual"]]
            lines.append("")
    return "\n".join(lines)


PROBLEM_KINDS = ("blocked", "manual")


def introduced(results, baseline):
    """The results cut down to blocked and manual items that the baseline results lack.

    Items are matched by table, kind and attribute, so a difference that already exists
    on the base branch is not attributed to the change being checked.
    """
    known = {(r["table_id"], kind, item["attribute"])
             for r in baseline for kind in PROBLEM_KINDS for item in r[kind]}
    new = []
    for r in results:
        items = {kind: [i for i in r[kind] if (r["table_id"], kind, i["attribute"]) not in known]
                 for kind in PROBLEM_KINDS}
        if any(items.values()):
            new.append(dict(r, applied=[], pending=[], failed=[], **items))
    return new


def _count(results, kinds):
    return sum(len(r[kind]) for r in results for kind in kinds)


def render_pr(results, baseline):
    """The pull request report: (markdown, number of new problems).

    The first line is a one-line status for the CI summary table.
    """
    new = introduced(results, baseline)
    n_new = _count(new, PROBLEM_KINDS)
    n_pending = _count(results, ("pending",))
    n_old = _count(results, PROBLEM_KINDS) - n_new
    if n_new:
        lines = [f"❌ {n_new} difference(s) from the production Portal tables that merging won't fix", "",
                 "This change makes the spec disagree with its Synapse table in a way the sync on "
                 "merge doesn't handle. Change the spec, or fix the table or data by hand first.", "",
                 render_problems(new)]
    elif n_pending:
        lines = [f"⚠️ Merging resizes {n_pending} column(s) in production Portal tables", ""]
    else:
        lines = ["✅ Merging changes nothing in the production Portal tables", ""]
    if n_pending:
        lines += ["## Applied to production on merge", "",
                  "`sync-portal-tables.yml` makes these changes to the live tables as soon as this "
                  "merges. The portal reads these tables directly, not through a snapshot, so "
                  "approving this PR changes what users see.", ""]
        for r in results:
            if r["pending"]:
                lines += [_heading(r), ""] + _change_table(r["pending"], with_reason=False) + [""]
    if n_old:
        lines += [f"_{n_old} other difference(s) already exist with the base branch's spec, so they "
                  "aren't caused by this change. They're tracked in the open `portal-table-sync` "
                  "issue._", ""]
    return "\n".join(lines), n_new


def summarize(results):
    counts = {k: sum(len(r[k]) for r in results) for k in ("applied", "pending", "blocked", "manual", "failed")}
    counts["bug"] = bool(counts["blocked"] or counts["failed"])
    return counts


def exit_code(summary):
    if summary["failed"]:
        return 3
    return 1 if summary["blocked"] or summary["manual"] or summary["pending"] else 0


def _memo(fn):
    """Cache Synapse reads so the baseline plan doesn't repeat the head plan's."""
    cache = {}

    def wrapper(*args):
        if args not in cache:
            cache[args] = fn(*args)
        return cache[args]
    return wrapper


def run(syn, specs, apply, read, fetch):
    """Compare and plan (with apply, also make the changes) for every class: (comparisons, results)."""
    comparisons, results = [], []
    for cls_name, spec in sorted(specs.items()):
        entity, columns = read(spec["table_id"])
        mismatches, schema_only = check.compare(spec["attributes"], columns)
        comparisons.append({
            "class": cls_name, "table_id": spec["table_id"], "table_name": entity.get("name"),
            "table_type": entity.get("concreteType", "").rsplit(".", 1)[-1],
            "mismatches": mismatches, "schema_only": schema_only,
            "row_size": check.check_row_size(spec["attributes"], columns),
        })
        results.append(sync_table(syn, cls_name, spec, entity, columns, apply, fetch))
    return comparisons, results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-dir", type=Path, required=True, help="directory for the report files")
    parser.add_argument("--apply", action="store_true", help="write the safe changes to Synapse")
    parser.add_argument("--baseline", type=Path, metavar="TEMPLATE_DIR",
                        help="read-only PR check against the base branch's modules/Template (writes pr.md)")
    args = parser.parse_args(argv)
    if args.apply and args.baseline:
        parser.error("--baseline is a read-only check and can't be combined with --apply")

    specs = check.load_specs()
    if not specs:
        print("No classes in modules/Template carry a synapse_table_id annotation.", file=sys.stderr)
        return 2

    try:
        import synapseclient

        syn = synapseclient.Synapse(silent=True)
        syn.login(silent=True)  # SYNAPSE_AUTH_TOKEN or ~/.synapseConfig
        read = _memo(lambda table_id: check.fetch_columns(syn, table_id))
        fetch = _memo(lambda table_id, column: fetch_values(syn, table_id, column))
        comparisons, results = run(syn, specs, args.apply, read, fetch)
        baseline = None
        if args.baseline is not None:
            # The base branch may not link any class to a table yet: then every item is new.
            _, baseline = run(syn, check.load_specs(args.baseline), False, read, fetch)
    except Exception as exc:  # network, auth or permission failure while reading
        print(f"Error reading Synapse tables: {exc}", file=sys.stderr)
        return 2

    summary = summarize(results)
    comparison, _ = check.render(comparisons)
    applied, problems = render_applied(results), render_problems(results)
    report = "\n".join([
        "## Comparison", "", comparison, "",
        f"## Plan ({'applied' if args.apply else 'not applied: run with --apply'})", "",
        f"Applied: {summary['applied']}, not applied yet: {summary['pending']}, blocked: {summary['blocked']}, "
        f"failed: {summary['failed']}, manual: {summary['manual']}.", "",
        applied, problems,
    ])

    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "report.md").write_text(report + "\n")
    for name, text in (("applied.md", applied), ("problems.md", problems)):
        path = args.out_dir / name
        if text.strip():
            path.write_text(text + "\n")
        elif path.exists():
            path.unlink()
    (args.out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(report)
    if baseline is None:
        return exit_code(summary)

    pr_report, n_new = render_pr(results, baseline)
    (args.out_dir / "pr.md").write_text(pr_report + "\n")
    print(pr_report)
    return 1 if n_new else 0


if __name__ == "__main__":
    sys.exit(main())
