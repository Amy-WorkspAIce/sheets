"""Incremental recalculation: after any edit, the kept values equal a full computation, and
the grid can be sent only what changed."""

import random
import time

from app import book, calc
from tests.conftest import AUTH


def full(data: dict) -> dict:
    return book.values(data)


def stored(data: dict, version: int = 1, wb_id: str = "wb") -> dict:
    return {"id": wb_id, "version": version, "data": data}


def test_random_edits_match_a_full_computation():
    rnd = random.Random(7)  # noqa: S311
    data = book.new_book(["S", "T"])
    cells = {}
    for r in range(1, 41):
        cells[f"A{r}"] = str(r)
        cells[f"B{r}"] = f"=A{r}*2"
        cells[f"C{r}"] = f"=SUM(A1:B{r})"
    cells["D1"] = "=SUM(C1:C40)+T!A1"
    cells["D2"] = "=VLOOKUP(5,A1:C40,3,FALSE)"
    data = book.apply(data, [{"op": "set", "sheet": "S", "cells": cells},
                             {"op": "set", "sheet": "T", "cells": {"A1": "=S!A3", "B1": "=A1*10"}}])  # fmt: skip
    wb_id = f"rand-{time.time()}"
    version = 1
    calc.values(stored(data, version, wb_id))
    choices = ["7", "", "=A2+A3", "=SUM(A1:A5)", "=T!B1", "x", "=1/0", "=B9", "=S!B3"]
    quick = 0
    for step in range(120):
        sheet = rnd.choice(["S", "T"])
        value = rnd.choice(choices)
        column = ("D" if sheet == "S" else "C") if value.startswith("=") else "A"
        a = f"{column}{rnd.randint(1, 42)}"
        new = book.apply(data, [{"op": "set", "sheet": sheet, "cells": {a: value}}])
        quick += calc.advance(wb_id, version, stored(new, version + 1, wb_id)) is not None
        data, version = new, version + 1
        assert calc.values(stored(data, version, wb_id)) == full(data), step
    assert quick > 30


def test_big_changes_and_renamed_sheets_compute_in_full():
    data = book.apply(book.new_book(["S"]), [{"op": "set", "sheet": "S",
                                              "cells": {f"A{r}": str(r) for r in range(1, 30)}}])  # fmt: skip
    calc.values(stored(data, 1, "big"))
    renamed = book.apply(data, [{"op": "rename_sheet", "sheet": "S", "name": "R"}])
    assert calc.advance("big", 1, stored(renamed, 2, "big")) is None
    assert calc.values(stored(renamed, 2, "big")) == full(renamed)
    sorted_ = book.apply(renamed, [{"op": "sort", "sheet": "R", "range": "A1:A29",
                                    "by": [{"col": "A", "desc": True}]}])  # fmt: skip
    calc.advance("big", 2, stored(sorted_, 3, "big"))
    assert calc.values(stored(sorted_, 3, "big")) == full(sorted_)


def test_an_unknown_version_is_computed_in_full():
    data = book.apply(book.new_book(["S"]), [{"op": "set", "sheet": "S", "cells": {"A1": "1"}}])
    calc.forget("gap")
    assert calc.advance("gap", 4, stored(data, 5, "gap")) is None
    assert calc.values(stored(data, 5, "gap")) == {data["sheets"][0]["id"]: {"A1": 1}}


def test_one_edit_in_a_big_workbook_is_fast():
    cells = {}
    for r in range(1, 10001):
        cells[f"A{r}"] = str(r)
        cells[f"B{r}"] = f"=A{r}*2"
    cells["C1"] = "=SUM(B1:B10000)"
    data = book.apply(book.new_book(["S"]), [{"op": "set", "sheet": "S", "cells": cells}])
    calc.values(stored(data, 1, "fast"))
    new = book.apply(data, [{"op": "set", "sheet": "S", "cells": {"A5": "100"}}])
    t = time.perf_counter()
    changed = calc.advance("fast", 1, stored(new, 2, "fast"))
    took = time.perf_counter() - t
    sid = data["sheets"][0]["id"]
    assert changed == {sid: {"A5": 100, "B5": 200, "C1": 100010000 + 190}}
    assert took < 0.5


def test_the_grid_can_ask_for_only_what_changed(client):
    wb = client.post("/api/workbooks", headers=AUTH, json={"title": "Delta"}).json()
    sid = wb["data"]["sheets"][0]["id"]
    url = f"/api/workbooks/{wb['id']}"
    first = client.patch(
        url,
        headers=AUTH,
        json={
            "ops": [
                {
                    "op": "set",
                    "sheet": sid,
                    "cells": {"A1": "1", "A2": "2", "A3": "=A1+A2", "B1": "x"},
                }
            ]
        },
    )
    v = first.json()["version"]
    got = client.patch(url, headers=AUTH, json={"delta": True, "ops": [
        {"op": "set", "sheet": sid, "cells": {"A1": "10%", "B1": None}}]}).json()  # fmt: skip
    assert "data" not in got and "values" not in got
    assert got["delta"]["base"] == v and got["version"] == v + 1
    assert got["delta"]["values"] == {sid: {"A1": 0.1, "A3": 2.1, "B1": None}}
    assert got["delta"]["sheets"] == [
        {"id": sid, "cells": {"A1": "10%", "B1": None}, "styles": {"A1": {"nf": "percent"}}}
    ]
    got = client.patch(url, headers=AUTH, json={"delta": True, "ops": [
        {"op": "freeze", "sheet": sid, "rows": 1, "cols": 0}]}).json()  # fmt: skip
    assert got["delta"]["sheets"][0]["whole"]["freeze"] == {"rows": 1, "cols": 0}
    assert got["delta"]["values"] == {}


def test_circular_references_compute_in_full_and_match():
    data = book.apply(book.new_book(["S"]), [{"op": "set", "sheet": "S", "cells": {
        "A1": "1", "A2": "=A3+1", "A3": "=A2+1", "A4": "=A1/0", "A5": "=SUM(A2:A4)"}}])  # fmt: skip
    calc.values(stored(data, 1, "loop"))
    new = book.apply(data, [{"op": "set", "sheet": "S", "cells": {"A1": "2"}}])
    assert calc.advance("loop", 1, stored(new, 2, "loop")) is None
    assert calc.values(stored(new, 2, "loop")) == full(new)
    fixed = book.apply(new, [{"op": "set", "sheet": "S", "cells": {"A3": "5"}}])
    calc.advance("loop", 2, stored(fixed, 3, "loop"))
    assert calc.values(stored(fixed, 3, "loop")) == full(fixed)
    again = book.apply(fixed, [{"op": "set", "sheet": "S", "cells": {"A1": "9"}}])
    assert calc.advance("loop", 3, stored(again, 4, "loop")) is not None
