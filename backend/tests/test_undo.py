"""v0.12: undo for every edit, including inserting and deleting rows or columns, sorting,
merging, sheets and sheet settings, worked out by the server (book.undo_ops)."""

import copy

import pytest

from app import book
from tests.conftest import AUTH


def rich() -> dict:
    data = book.new_book(["Data", "Report"])
    return book.apply(data, [
        {"op": "set", "sheet": "Data", "cells": {"A1": "Name", "B1": "Score", "A2": "Cy", "B2": "3",
                                                 "A3": "Al", "B3": "9", "A4": "Bo", "B4": "5",
                                                 "B6": "=SUM(B2:B4)"}},
        {"op": "set", "sheet": "Report", "cells": {"A1": "=Data!B6", "A2": "=Data!B3*2"}},
        {"op": "style", "sheet": "Data", "cells": {"B2": {"b": True, "bg": "#fff3c4"},
                                                   "A1": {"bd": {"b": "thin"}}}},
        {"op": "merge", "sheet": "Report", "range": "C1:D1"},
        {"op": "add_cf", "sheet": "Data", "rule": {"range": "B2:B4", "type": "greater",
                                                   "value": 4, "style": {"bg": "#ffcccc"}}},
        {"op": "add_validation", "sheet": "Data", "rule": {"range": "B2:B4", "type": "number",
                                                           "op": "between", "value": 0,
                                                           "value2": 10}},
        {"op": "freeze", "sheet": "Data", "rows": 1, "cols": 0},
        {"op": "width", "sheet": "Data", "col": "A", "px": 160},
    ])  # fmt: skip


def same(a: dict, b: dict) -> bool:
    """Equal workbook content (sheet ids, order and every part)."""
    return book.ensure(copy.deepcopy(a)) == book.ensure(copy.deepcopy(b))


EDITS = [
    [{"op": "insert_rows", "sheet": "Data", "at": 1, "count": 2}],
    [{"op": "delete_rows", "sheet": "Data", "at": 2, "count": 1}],
    [{"op": "insert_cols", "sheet": "Data", "at": 0, "count": 1}],
    [{"op": "delete_cols", "sheet": "Data", "at": 0, "count": 1}],
    [{"op": "sort", "sheet": "Data", "range": "A1:B4", "header": True, "by": [{"col": "B"}]}],
    [{"op": "merge", "sheet": "Data", "range": "A2:B3"}],
    [{"op": "unmerge", "sheet": "Report", "range": "C1"}],
    [{"op": "delete_sheet", "sheet": "Data"}],
    [{"op": "add_sheet", "name": "New", "id": "newsheet"}],
    [{"op": "rename_sheet", "sheet": "Data", "name": "Scores"}],
    [{"op": "move_sheet", "sheet": "Report", "to": 0}],
    [{"op": "freeze", "sheet": "Data", "rows": 0, "cols": 2}],
    [{"op": "set_filter", "sheet": "Data", "range": "A1:B4",
      "criteria": {"B": {"op": "greater", "value": 4}}}],
    [{"op": "clear_cf", "sheet": "Data"}],
    [{"op": "clear_validation", "sheet": "Data"}],
    [{"op": "add_chart", "sheet": "Data", "chart": {"id": "c1", "type": "bar", "range": "A1:B4"}}],
    [{"op": "width", "sheet": "Data", "col": "A", "px": 60}],
    [{"op": "grow", "sheet": "Data", "rows": 500}],
    [{"op": "style", "sheet": "Data", "cells": {"B2": None, "C9": {"i": True}}},
     {"op": "set", "sheet": "Data", "cells": {"B2": None, "C9": "x"}}],
]  # fmt: skip


@pytest.mark.parametrize("ops", EDITS, ids=lambda ops: ops[0]["op"])
def test_undo_puts_back_exactly_what_was_there(ops):
    before = rich()
    after = book.apply(before, ops)
    assert not same(before, after) or ops[0]["op"] == "grow"
    back = book.apply(after, book.undo_ops(before, after, ops))
    for s in ("Data", "Report"):
        if any(x["name"] == s for x in back["sheets"]):
            assert (
                book.values(back)[book.find_sheet(back, s)["id"]]
                == book.values(before)[book.find_sheet(before, s)["id"]]
            )
    if ops[0]["op"] != "grow":
        assert same(back, before)


@pytest.mark.parametrize("ops", EDITS[:6], ids=lambda ops: ops[0]["op"])
def test_redo_after_undo_gives_the_same_result(ops):
    before = rich()
    after = book.apply(before, ops)
    back = book.apply(after, book.undo_ops(before, after, ops))
    again = book.apply(back, ops)
    assert same(again, after)


def test_undoing_an_insert_deletes_just_those_rows_and_keeps_others_edits():
    before = rich()
    ops = [{"op": "insert_rows", "sheet": "Data", "at": 1, "count": 1}]
    after = book.apply(before, ops)
    undo = book.undo_ops(before, after, ops)
    assert undo == [{"op": "delete_rows", "sheet": "Data", "at": 1, "count": 1}]
    someone = book.apply(after, [{"op": "set", "sheet": "Data", "cells": {"D9": "kept"}}])
    back = book.apply(someone, undo)
    assert book.find_sheet(back, "Data")["cells"]["D8"] == "kept"


def test_undoing_a_sort_only_touches_that_sheet():
    before = rich()
    ops = [{"op": "sort", "sheet": "Data", "range": "A1:B4", "header": True, "by": [{"col": "A"}]}]
    after = book.apply(before, ops)
    undo = book.undo_ops(before, after, ops)
    assert {op["sheet"] for op in undo} == {book.find_sheet(before, "Data")["id"]}
    assert {op["op"] for op in undo} <= {"set", "style"}


def test_undo_does_not_trip_validation():
    data = book.apply(book.new_book(["S"]), [
        {"op": "set", "sheet": "S", "cells": {"A1": "50"}},
        {"op": "add_validation", "sheet": "S", "rule": {"range": "A1:A5", "type": "number",
                                                        "op": "between", "value": 0, "value2": 10,
                                                        "reject": True}},
    ])  # fmt: skip
    ops = [{"op": "delete_rows", "sheet": "S", "at": 0, "count": 1}]
    after = book.apply(data, ops)
    back = book.apply(after, book.undo_ops(data, after, ops))
    assert book.find_sheet(back, "S")["cells"]["A1"] == "50"


def test_set_sheet_only_takes_sheet_settings():
    data = rich()
    with pytest.raises(book.BookError):
        book.apply(data, [{"op": "set_sheet", "sheet": "Data", "props": {"cells": {}}}])
    out = book.apply(data, [{"op": "set_sheet", "sheet": "Data",
                             "props": {"freeze": {"rows": 2, "cols": 1}, "merges": ["E1:F2"]}}])  # fmt: skip
    s = book.find_sheet(out, "Data")
    assert s["freeze"] == {"rows": 2, "cols": 1} and s["merges"] == ["E1:F2"]


def test_restore_sheet_cannot_duplicate_a_sheet():
    data = rich()
    s = copy.deepcopy(book.find_sheet(data, "Data"))
    with pytest.raises(book.BookError):
        book.apply(data, [{"op": "restore_sheet", "sheet": s}])


def test_edit_api_returns_undo_and_events_say_when_cells_moved(client):
    wb = client.post("/api/workbooks", json={"title": "U"}, headers=AUTH).json()
    sid = wb["data"]["sheets"][0]["id"]
    put = {"op": "set", "sheet": sid, "cells": {"A1": "b", "A2": "a"}}
    r = client.patch(f"/api/workbooks/{wb['id']}", json={"ops": [put], "delta": True},
                     headers=AUTH)  # fmt: skip
    assert r.status_code == 200 and "undo" not in r.json()
    sort = {"op": "sort", "sheet": sid, "range": "A1:A2", "by": [{"col": "A"}]}
    r = client.patch(f"/api/workbooks/{wb['id']}", json={"ops": [sort], "delta": True,
                                                          "undo": True}, headers=AUTH)  # fmt: skip
    assert r.status_code == 200
    undo = r.json()["undo"]
    r = client.patch(f"/api/workbooks/{wb['id']}", json={"ops": undo}, headers=AUTH)
    assert r.json()["data"]["sheets"][0]["cells"] == {"A1": "b", "A2": "a"}
    assert book.reshapes([sort]) and not book.reshapes([put])
