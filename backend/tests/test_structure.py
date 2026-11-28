"""v0.2: inserting and deleting rows and columns, sort, filter, freeze, merges, conditional
formats, and their trip through Excel files."""

import io

import pytest
from openpyxl import load_workbook

from app import book
from app.structure import rewrite_for_shift, shift_formula
from tests.conftest import AUTH


def apply(data, *ops):
    return book.apply(data, list(ops))


def two_sheets() -> dict:
    data = book.new_book(["Data", "Report"])
    return apply(
        data,
        {"op": "set", "sheet": "Data", "cells": {"A1": "1", "A2": "2", "A3": "3", "A4": "=SUM(A1:A3)",
                                                 "B1": "=A2*10", "B2": "=$A$3+A1"}},
        {"op": "set", "sheet": "Report", "cells": {"A1": "=Data!A3", "A2": "=SUM(Data!A1:A3)",
                                                   "A3": "='Data'!$A$2", "A4": "=A1"}},
    )  # fmt: skip


def cells(data, sheet="Data"):
    return book.find_sheet(data, sheet)["cells"]


def vals(data, sheet="Data"):
    return book.values(data)[book.find_sheet(data, sheet)["id"]]


@pytest.mark.parametrize(
    ("formula", "axis", "at", "count", "delete", "expected"),
    [
        ("=A5+1", "rows", 2, 1, False, "=A6+1"),
        ("=A1+1", "rows", 2, 1, False, "=A1+1"),
        ("=$A$5", "rows", 2, 3, False, "=$A$8"),
        ("=SUM(A1:A10)", "rows", 4, 2, False, "=SUM(A1:A12)"),
        ("=SUM(A1:A10)", "rows", 0, 1, False, "=SUM(A2:A11)"),
        ("=A5", "rows", 4, 1, True, "=#REF!"),
        ("=A6", "rows", 4, 1, True, "=A5"),
        ("=SUM(A1:A10)", "rows", 2, 3, True, "=SUM(A1:A7)"),
        ("=SUM(A5:A10)", "rows", 2, 4, True, "=SUM(A3:A6)"),
        ("=SUM(A3:A4)", "rows", 2, 2, True, "=SUM(#REF!)"),
        ("=C1+B1", "cols", 1, 1, False, "=D1+C1"),
        ("=C1+B1", "cols", 1, 1, True, "=B1+#REF!"),
        ('="B1"&B1', "cols", 0, 1, False, '="B1"&C1'),
        ("=LOG10(A2)", "rows", 0, 1, False, "=LOG10(A3)"),
        ("=Other!A5+A5", "rows", 0, 1, False, "=Other!A5+A6"),
    ],
)
def test_rewrite_for_shift(formula, axis, at, count, delete, expected):
    assert rewrite_for_shift(formula, "Data", "Data", axis, at, count, delete) == expected


def test_shift_formula():
    assert shift_formula("=B5*2+$C$1", -3, 0) == "=B2*2+$C$1"
    assert shift_formula("=A1", -1, 0) == "=#REF!"


def test_insert_and_delete_rows_across_sheets():
    data = apply(two_sheets(), {"op": "insert_rows", "sheet": "Data", "at": 1, "count": 2})
    c = cells(data)
    assert c["A1"] == "1" and "A2" not in c and c["A4"] == "2" and c["A6"] == "=SUM(A1:A5)"
    assert c["B1"] == "=A4*10" and c["B4"] == "=$A$5+A1"
    r = cells(data, "Report")
    assert r == {"A1": "=Data!A5", "A2": "=SUM(Data!A1:A5)", "A3": "='Data'!$A$4", "A4": "=A1"}
    assert vals(data)["A6"] == 6 and vals(data, "Report")["A2"] == 6

    data = apply(
        data, {"op": "delete_rows", "sheet": "Data", "at": 3, "count": 1}
    )  # row 4: the "2"
    assert cells(data, "Report")["A3"] == "=#REF!" and vals(data, "Report")["A3"] == "#REF!"
    assert cells(data)["A5"] == "=SUM(A1:A4)" and vals(data)["A5"] == 4


def test_insert_and_delete_columns():
    data = apply(
        two_sheets(),
        {"op": "width", "sheet": "Data", "col": "B", "px": 200},
        {"op": "insert_cols", "sheet": "Data", "at": 0, "count": 1},
    )
    s = book.find_sheet(data, "Data")
    assert (
        s["cells"]["B4"] == "=SUM(B1:B3)"
        and s["cells"]["C2"] == "=$B$3+B1"
        and s["widths"] == {"C": 200}
    )
    assert cells(data, "Report")["A1"] == "=Data!B3"
    data = apply(data, {"op": "delete_cols", "sheet": "Data", "at": 1, "count": 1})
    assert cells(data)["B1"] == "=#REF!*10"
    with pytest.raises(book.BookError):
        apply(data, {"op": "delete_rows", "sheet": "Data", "at": 500, "count": 1})


def test_extras_follow_rows():
    data = apply(
        book.new_book(),
        {"op": "merge", "sheet": "Sheet1", "range": "A5:B5"},
        {"op": "add_cf", "sheet": "Sheet1", "rule": {"range": "C3:C9", "type": "greater", "value": "10"}},
        {"op": "add_chart", "sheet": "Sheet1", "chart": {"id": "c1", "range": "A2:B9", "anchor": "E6"}},
        {"op": "set_filter", "sheet": "Sheet1", "range": "A1:C20", "criteria": {"C": {"op": ">", "value": 1}}},
        {"op": "insert_rows", "sheet": "Sheet1", "at": 0, "count": 1},
        {"op": "insert_cols", "sheet": "Sheet1", "at": 0, "count": 1},
    )  # fmt: skip
    s = data["sheets"][0]
    assert s["merges"] == ["B6:C6"]
    assert s["cf"][0]["range"] == "D4:D10" and s["cf"][0]["value"] == 10
    assert (s["charts"][0]["range"], s["charts"][0]["anchor"]) == ("B3:C10", "F7")
    assert s["filter"] == {"range": "B2:D21", "criteria": {"D": {"op": ">", "value": 1}}}
    data = apply(data, {"op": "delete_rows", "sheet": "Sheet1", "at": 5, "count": 1})
    assert data["sheets"][0]["merges"] == []


def test_sort():
    data = apply(
        book.new_book(),
        {"op": "set", "sheet": "Sheet1", "cells": {
            "A1": "Name", "B1": "Score", "C1": "Double",
            "A2": "Bo", "B2": "7", "C2": "=B2*2",
            "A3": "ann", "B3": "12", "C3": "=B3*2",
            "A4": "Cy", "B4": "", "C4": "=B4*2",
            "A5": "Al", "B5": "7", "C5": "=B5*2"}},
        {"op": "style", "sheet": "Sheet1", "cells": {"A3": {"b": True}}},
    )  # fmt: skip
    data = apply(data, {"op": "sort", "sheet": "Sheet1", "range": "A1:C5", "header": True,
                        "by": [{"col": "B", "desc": True}, {"col": "A"}]})  # fmt: skip
    s = data["sheets"][0]
    assert [s["cells"].get(f"A{r}") for r in range(1, 6)] == ["Name", "ann", "Al", "Bo", "Cy"]
    assert s["cells"]["C2"] == "=B2*2" and vals(data, "Sheet1")["C2"] == 24
    assert s["styles"] == {"A2": {"b": True}}
    asc = apply(data, {"op": "sort", "sheet": "Sheet1", "range": "A2:A5", "by": [{"col": "A"}]})
    assert [asc["sheets"][0]["cells"][f"A{r}"] for r in range(2, 6)] == ["Al", "ann", "Bo", "Cy"]
    with pytest.raises(book.BookError):
        apply(data, {"op": "sort", "sheet": "Sheet1", "range": "A1:B5", "by": [{"col": "D"}]})


def test_merge_freeze_cf_rules():
    data = apply(book.new_book(), {"op": "set", "sheet": "Sheet1", "cells": {"A1": "Title", "B1": "x"}},
                 {"op": "merge", "sheet": "Sheet1", "range": "A1:C1"},
                 {"op": "freeze", "sheet": "Sheet1", "rows": 1, "cols": 2})  # fmt: skip
    s = data["sheets"][0]
    assert (
        s["cells"] == {"A1": "Title"}
        and s["merges"] == ["A1:C1"]
        and s["freeze"] == {"rows": 1, "cols": 2}
    )
    with pytest.raises(book.BookError, match="overlaps"):
        apply(data, {"op": "merge", "sheet": "Sheet1", "range": "B1:B2"})
    data = apply(data, {"op": "unmerge", "sheet": "Sheet1", "range": "B1"})
    assert data["sheets"][0]["merges"] == []
    for bad in ({"range": "A1", "type": "huge"}, {"range": "A1", "type": "greater"},
                {"range": "A1", "type": "between", "value": 1}, {"range": "nope", "type": "blank"},
                {"range": "A1", "type": "blank", "style": {"bg": "red"}}):  # fmt: skip
        with pytest.raises(book.BookError):
            apply(data, {"op": "add_cf", "sheet": "Sheet1", "rule": bad})
    data = apply(data, {"op": "add_cf", "sheet": "Sheet1", "rule": {"id": "r1", "range": "B2:B9", "type": "color_scale"}},
                 {"op": "add_cf", "sheet": "Sheet1", "rule": {"range": "C2:C9", "type": "text_contains", "value": "late"}})  # fmt: skip
    assert data["sheets"][0]["cf"][0]["low"] == "#eb6834"
    data = apply(data, {"op": "delete_cf", "sheet": "Sheet1", "id": "r1"})
    assert len(data["sheets"][0]["cf"]) == 1
    data = apply(data, {"op": "clear_cf", "sheet": "Sheet1"})
    assert data["sheets"][0]["cf"] == []


def test_old_workbooks_get_the_extras(client):
    wb = client.post("/api/workbooks", headers=AUTH, json={"title": "Old"}).json()
    db = client.app.state.books.db
    with db.connect() as conn:  # a workbook saved by v0.1
        conn.execute("UPDATE workbooks SET data = ? WHERE id = ?",
                     ('{"sheets": [{"id": "s1", "name": "Sheet1", "rows": 100, "cols": 26, "cells": {"A1": "1"}, "styles": {}, "widths": {}}]}', wb["id"]))  # fmt: skip
    got = client.get(f"/api/workbooks/{wb['id']}", headers=AUTH).json()
    assert got["data"]["sheets"][0]["merges"] == [] and got["data"]["sheets"][0]["filter"] is None
    resp = client.patch(
        f"/api/workbooks/{wb['id']}",
        headers=AUTH,
        json={"ops": [{"op": "freeze", "sheet": "s1", "rows": 1}]},
    )
    assert resp.status_code == 200 and resp.json()["data"]["sheets"][0]["freeze"]["rows"] == 1


def test_xlsx_keeps_merges_freeze_and_rules(client):
    wb = client.post("/api/workbooks", headers=AUTH, json={"title": "Fancy"}).json()
    sid = wb["data"]["sheets"][0]["id"]
    ops = [
        {"op": "set", "sheet": sid, "cells": {"A1": "Report", "A2": "5", "A3": "50"}},
        {"op": "merge", "sheet": sid, "range": "A1:C1"},
        {"op": "freeze", "sheet": sid, "rows": 1, "cols": 1},
        {"op": "add_cf", "sheet": sid, "rule": {"range": "A2:A3", "type": "greater", "value": 10,
                                               "style": {"bg": "#1baf7a"}}},
        {"op": "add_cf", "sheet": sid, "rule": {"range": "B2:B3", "type": "color_scale"}},
        {"op": "add_cf", "sheet": sid, "rule": {"range": "C2:C3", "type": "text_contains", "value": "x"}},
    ]  # fmt: skip
    assert (
        client.patch(f"/api/workbooks/{wb['id']}", headers=AUTH, json={"ops": ops}).status_code
        == 200
    )
    raw = client.get(f"/api/workbooks/{wb['id']}/export?format=xlsx", headers=AUTH).content
    ws = load_workbook(io.BytesIO(raw)).active
    assert [str(m) for m in ws.merged_cells.ranges] == ["A1:C1"] and ws.freeze_panes == "B2"
    assert len(ws.conditional_formatting) == 3

    back = client.post(
        "/api/import", headers=AUTH, files={"file": ("fancy.xlsx", raw, "application/x")}
    ).json()
    s = back["data"]["sheets"][0]
    assert s["merges"] == ["A1:C1"] and s["freeze"] == {"rows": 1, "cols": 1}
