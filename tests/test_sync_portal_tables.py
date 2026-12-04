"""Planning and apply logic of utils/sync_portal_tables.py, against a fake Synapse client.

No Synapse access needed: the live sync runs in sync-portal-tables.yml.
"""

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "utils"))
SPEC = importlib.util.spec_from_file_location("sync_portal_tables", REPO_ROOT / "utils" / "sync_portal_tables.py")
SYNC = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SYNC)

TABLE = "org.sagebionetworks.repo.model.table.TableEntity"
COLLECTION = "org.sagebionetworks.repo.model.table.DatasetCollection"
MATVIEW = "org.sagebionetworks.repo.model.table.MaterializedView"


def _spec(multivalued=False, items=None, length=None):
    return {"multivalued": multivalued, "maximum_cardinality": items, "maxLength": length}


def _col(cid, name, column_type, size=None, items=None):
    return {"id": cid, "name": name, "columnType": column_type, "maximumSize": size, "maximumListLength": items}


class FakeSynapse:
    """Just enough of synapseclient.Synapse for sync_table: columns, values, schema changes."""

    def __init__(self, columns, values=None, reject=None):
        self.columns = [dict(c) for c in columns]
        self.values = values or {}
        self.reject = reject
        self.created, self.transactions, self.queried = [], [], []
        self._next_id = 1000

    def restGET(self, uri):
        if uri.endswith("/column"):
            return {"results": [dict(c) for c in self.columns]}
        return {"id": uri.rsplit("/", 1)[-1]}

    def restPOST(self, uri, body):
        assert uri == "/column"
        model = json.loads(body)
        assert "id" not in model
        self._next_id += 1
        model["id"] = str(self._next_id)
        self.created.append(model)
        return model

    def _waitForAsync(self, uri, request):
        self.transactions.append((uri, request))
        if self.reject:
            raise RuntimeError(self.reject)
        change = request["changes"][0]
        models = {c["id"]: c for c in self.columns + self.created}
        self.columns = [models[cid] for cid in change["orderedColumnIds"]]
        return {}

    def tableQuery(self, sql, resultsAs):
        assert resultsAs == "rowset"
        name = re.search(r'SELECT "([^"]+)"', sql).group(1)
        self.queried.append(name)
        return [{"rowId": rid, "values": [v]} for rid, v in self.values.get(name, [])]


def _sync(syn, attributes, apply=True, concrete=TABLE):
    entity = {"name": "T", "concreteType": concrete}
    spec = {"table_id": "syn1", "attributes": attributes}
    return SYNC.sync_table(syn, "Cls", spec, entity, [dict(c) for c in syn.columns], apply)


# ------------------------------------------------------------------- plan_table

def test_plan_sorts_differences():
    attributes = {
        "same": _spec(length=50),
        "wider": _spec(length=500),
        "items": _spec(multivalued=True, items=8, length=30),
        "listness": _spec(multivalued=True, items=3, length=50),
        "nolimit": _spec(),
        "nocolumn": _spec(length=10),
        "schemaonly": _spec(),
    }
    columns = [
        _col("1", "same", "STRING", 50),
        _col("2", "wider", "STRING", 80),
        _col("3", "items", "STRING_LIST", 30, 5),
        _col("4", "listness", "STRING", 50),
        _col("5", "nolimit", "STRING", 100),
        _col("6", "notinspec", "STRING", 10),
    ]
    changes, manual = SYNC.plan_table(attributes, columns, "TableEntity")
    assert {c["attribute"]: SYNC.describe(c) for c in changes} == {
        "wider": "maximumSize 80 → 500",
        "items": "maximumListLength 5 → 8",
    }
    assert sorted(m["attribute"] for m in manual) == ["listness", "nocolumn", "nolimit"]


def test_materialized_view_changes_are_manual():
    changes, manual = SYNC.plan_table({"a": _spec(length=100)}, [_col("1", "a", "STRING", 50)], "MaterializedView")
    assert changes == []
    assert "materialized view" in manual[0]["reason"]


# -------------------------------------------------------- narrows / conflicts

def test_narrows():
    column = _col("1", "a", "STRING_LIST", 50, 5)
    assert not SYNC.narrows({"column": column, "maximumSize": 60, "maximumListLength": None})
    assert SYNC.narrows({"column": column, "maximumSize": 40, "maximumListLength": None})
    assert SYNC.narrows({"column": column, "maximumSize": 60, "maximumListLength": 3})
    unset = _col("2", "b", "STRING_LIST", 50, None)
    assert SYNC.narrows({"column": unset, "maximumSize": None, "maximumListLength": 10})


def test_conflicts_checks_length_and_item_count():
    change = {"column": _col("1", "a", "STRING_LIST", 50, 5), "maximumSize": 5, "maximumListLength": 2}
    rows = [(1, ["ok", "fine"]), (2, ["toolong"]), (3, ["a", "b", "c"]), (4, None)]
    assert SYNC.conflicts(change, rows) == [(2, "7 chars"), (3, "3 items")]
    single = {"column": _col("2", "b", "STRING", 50), "maximumSize": 3, "maximumListLength": None}
    assert SYNC.conflicts(single, [(1, "abc"), (2, "abcd")]) == [(2, "4 chars")]


# ----------------------------------------------------------------- sync_table

def test_widening_is_applied_without_reading_values():
    syn = FakeSynapse([_col("1", "id", "ENTITYID"), _col("2", "citation", "STRING", 80),
                       _col("3", "country", "STRING_LIST", 13, 5)])
    result = _sync(syn, {"citation": _spec(length=500), "country": _spec(multivalued=True, items=5, length=60)},
                   concrete=COLLECTION)
    assert [c["attribute"] for c in result["applied"]] == ["citation", "country"]
    assert result["verified"] is True
    assert syn.queried == []

    uri, request = syn.transactions[0]
    assert uri == "/entity/syn1/table/transaction/async"
    change = request["changes"][0]
    assert change["concreteType"].endswith("TableSchemaChangeRequest")
    assert change["changes"] == [{"oldColumnId": "2", "newColumnId": "1001"},
                                 {"oldColumnId": "3", "newColumnId": "1002"}]
    assert change["orderedColumnIds"] == ["1", "1001", "1002"]  # order kept
    assert syn.created[0] == {"name": "citation", "columnType": "STRING", "maximumSize": 500,
                              "maximumListLength": None, "id": "1001"}


def test_narrowing_that_fits_is_applied():
    syn = FakeSynapse([_col("1", "name", "STRING", 100)], values={"name": [(1, "short"), (2, "x" * 76)]})
    result = _sync(syn, {"name": _spec(length=76)})
    assert syn.queried == ["name"]
    assert [c["attribute"] for c in result["applied"]] == ["name"]


def test_narrowing_that_does_not_fit_is_blocked_and_nothing_is_written():
    syn = FakeSynapse([_col("1", "name", "STRING", 100)], values={"name": [(78524699, "x" * 83)]})
    result = _sync(syn, {"name": _spec(length=76)}, concrete=COLLECTION)
    assert result["applied"] == [] and syn.created == [] and syn.transactions == []
    assert "1 current value(s) would not fit: syn78524699 (83 chars)" in result["blocked"][0]["reason"]
    assert SYNC.summarize([result])["bug"] is True


def test_blocked_column_does_not_hold_back_others():
    syn = FakeSynapse([_col("1", "name", "STRING", 100), _col("2", "doi", "STRING", 50)],
                      values={"name": [(1, "x" * 83)]})
    result = _sync(syn, {"name": _spec(length=76), "doi": _spec(length=60)})
    assert [c["attribute"] for c in result["blocked"]] == ["name"]
    assert [c["attribute"] for c in result["applied"]] == ["doi"]


def test_over_synapse_string_max_is_blocked():
    syn = FakeSynapse([_col("1", "text", "STRING", 500)])
    result = _sync(syn, {"text": _spec(length=2000)})
    assert "at most 1000 characters" in result["blocked"][0]["reason"]
    assert syn.transactions == []


def test_row_size_over_limit_blocks_the_table():
    columns = [_col(str(i), f"c{i}", "STRING", 100) for i in range(150)]  # 60,000 bytes
    syn = FakeSynapse(columns)
    result = _sync(syn, {"c0": _spec(length=1000), "c1": _spec(length=1000)})  # 67,200 bytes
    assert len(result["blocked"]) == 2 and "over Synapse's 64,000-byte limit" in result["blocked"][0]["reason"]
    assert syn.transactions == []


def test_without_apply_changes_are_pending():
    syn = FakeSynapse([_col("1", "citation", "STRING", 80)])
    result = _sync(syn, {"citation": _spec(length=500)}, apply=False)
    assert [c["attribute"] for c in result["pending"]] == ["citation"]
    assert syn.created == [] and syn.transactions == []
    assert SYNC.exit_code(SYNC.summarize([result])) == 1


def test_rejected_change_is_reported_as_failed():
    syn = FakeSynapse([_col("1", "citation", "STRING", 80)], reject="Too much data per column")
    result = _sync(syn, {"citation": _spec(length=500)})
    assert result["applied"] == []
    assert result["failed"][0]["reason"] == "Too much data per column"
    summary = SYNC.summarize([result])
    assert summary["bug"] is True and SYNC.exit_code(summary) == 3


def test_in_sync_table_needs_nothing():
    syn = FakeSynapse([_col("1", "a", "STRING", 50)])
    result = _sync(syn, {"a": _spec(length=50)})
    summary = SYNC.summarize([result])
    assert SYNC.exit_code(summary) == 0 and syn.transactions == []
    assert SYNC.render_applied([result]) == "" and SYNC.render_problems([result]) == ""


# ------------------------------------------------------------------- rendering

def test_problem_report_sections():
    syn = FakeSynapse([_col("1", "name", "STRING", 100), _col("2", "tags", "STRING", 50)],
                      values={"name": [(5, "x" * 90)]})
    result = _sync(syn, {"name": _spec(length=76), "tags": _spec(multivalued=True, items=3, length=50)})
    problems = SYNC.render_problems([result])
    assert "## Blocked: the spec can't be applied as it is" in problems
    assert "row 5 (90 chars)" in problems  # TableEntity rows aren't Synapse IDs
    assert "## Needs a manual change" in problems and "`tags`" in problems


def test_applied_report_flags_unverified_changes():
    result = {"class": "C", "table_id": "syn1", "table_name": "T", "verified": False,
              "applied": [{"attribute": "a", "column": _col("1", "a", "STRING", 10),
                           "maximumSize": 20, "maximumListLength": None}]}
    text = SYNC.render_applied([result])
    assert "maximumSize 10 → 20" in text and "still differ from the spec" in text


@pytest.mark.parametrize("counts,code", [
    ({"failed": 1, "blocked": 0, "manual": 0, "pending": 0}, 3),
    ({"failed": 0, "blocked": 1, "manual": 0, "pending": 0}, 1),
    ({"failed": 0, "blocked": 0, "manual": 1, "pending": 0}, 1),
    ({"failed": 0, "blocked": 0, "manual": 0, "pending": 0}, 0),
])
def test_exit_codes(counts, code):
    assert SYNC.exit_code(counts) == code


# ------------------------------------------------------- --baseline (PR check)

def _result(table_id="syn1", **items):
    base = {"class": "C", "table_id": table_id, "table_name": "T",
            "applied": [], "pending": [], "blocked": [], "manual": [], "failed": []}
    return dict(base, **items)


def test_introduced_ignores_problems_the_base_branch_already_has():
    old = {"attribute": "a", "reason": "already there"}
    new = {"attribute": "b", "reason": "caused by this change"}
    results = [_result(manual=[old, new])]
    baseline = [_result(manual=[old])]
    (only,) = SYNC.introduced(results, baseline)
    assert only["manual"] == [new] and only["pending"] == []


def test_introduced_counts_a_new_kind_of_problem_on_the_same_column():
    item = {"attribute": "a", "reason": "r"}
    assert SYNC.introduced([_result(blocked=[item])], [_result(manual=[item])])


def test_introduced_with_no_baseline_spec_counts_everything():
    item = {"attribute": "a", "reason": "r"}
    assert SYNC.introduced([_result(table_id="syn2", manual=[item])], []) != []


def test_pr_report_fails_only_on_new_problems_and_lists_pending_changes():
    syn = FakeSynapse([_col("1", "wider", "STRING", 50), _col("2", "listness", "STRING", 50)])
    head = _sync(syn, {"wider": _spec(length=100), "listness": _spec(multivalued=True, items=3, length=50)},
                 apply=False)
    base = _sync(syn, {"wider": _spec(length=50), "listness": _spec(length=50)}, apply=False)
    text, n_new = SYNC.render_pr([head], [base])
    assert n_new == 1 and text.startswith("❌")
    assert "`listness`" in text
    assert "## Applied to production on merge" in text and "maximumSize 50 → 100" in text
    assert syn.transactions == []

    # The same problem already on the base branch is reported but doesn't fail.
    text, n_new = SYNC.render_pr([head], [head])
    assert n_new == 0 and text.startswith("⚠️")
    assert "1 other difference(s) already exist" in text


def test_pr_report_when_nothing_changes():
    syn = FakeSynapse([_col("1", "a", "STRING", 50)])
    result = _sync(syn, {"a": _spec(length=50)}, apply=False)
    text, n_new = SYNC.render_pr([result], [result])
    assert n_new == 0 and text.startswith("✅")


def test_sync_table_reads_values_through_the_given_fetcher():
    syn = FakeSynapse([_col("1", "a", "STRING", 100)])
    calls = []

    def fetch(table_id, column):
        calls.append((table_id, column))
        return [(1, "x" * 90)]

    result = _sync_with(syn, {"a": _spec(length=50)}, fetch)
    assert calls == [("syn1", "a")] and syn.queried == []
    assert [c["attribute"] for c in result["blocked"]] == ["a"]


def _sync_with(syn, attributes, fetch):
    entity = {"name": "T", "concreteType": TABLE}
    spec = {"table_id": "syn1", "attributes": attributes}
    return SYNC.sync_table(syn, "Cls", spec, entity, [dict(c) for c in syn.columns], False, fetch)


def test_baseline_and_apply_are_exclusive(tmp_path):
    with pytest.raises(SystemExit):
        SYNC.main(["--out-dir", str(tmp_path), "--apply", "--baseline", str(tmp_path)])
