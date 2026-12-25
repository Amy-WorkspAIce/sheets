"""The web API: workbooks, edits, history, import and export."""

import io

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from tests.conftest import AUTH


def new(client, title="Budget") -> dict:
    resp = client.post("/api/workbooks", headers=AUTH, json={"title": title})
    assert resp.status_code == 201
    return resp.json()


def edit(c, wb_id, ops, **extra):
    return c.patch(f"/api/workbooks/{wb_id}", headers=AUTH, json={"ops": ops, **extra})


def test_create_edit_and_compute(client):
    wb = new(client)
    sid = wb["data"]["sheets"][0]["id"]
    assert wb["data"]["sheets"][0]["name"] == "Sheet1" and wb["values"] == {sid: {}}

    resp = edit(client, wb["id"], [{"op": "set", "sheet": sid,
                                    "cells": {"A1": "10", "A2": "$5", "A3": "=A1+A2", "B1": "12%"}}])  # fmt: skip
    assert resp.status_code == 200
    got = resp.json()
    assert got["values"][sid] == {"A1": 10, "A2": 5, "A3": 15, "B1": 0.12}
    styles = got["data"]["sheets"][0]["styles"]
    assert styles["A2"] == {"nf": "currency"} and styles["B1"] == {"nf": "percent"}

    got = edit(client, wb["id"], [
        {"op": "set", "sheet": sid, "cells": {"A2": None}},
        {"op": "style", "sheet": sid, "cells": {"A1": {"b": True, "align": "center"}}},
        {"op": "width", "sheet": sid, "col": "A", "px": 180},
        {"op": "add_sheet", "name": "Data"},
        {"op": "set", "sheet": "Data", "cells": {"A1": "=Sheet1!A3*2"}},
    ]).json()  # fmt: skip
    data_id = got["data"]["sheets"][1]["id"]
    assert got["values"][sid]["A3"] == 10 and got["values"][data_id]["A1"] == 20
    assert got["data"]["sheets"][0]["styles"]["A1"] == {"b": True, "align": "center"}
    assert got["data"]["sheets"][0]["widths"] == {"A": 180}

    got = edit(client, wb["id"], [{"op": "rename_sheet", "sheet": sid, "name": "Q3 plan"}]).json()
    assert got["data"]["sheets"][1]["cells"]["A1"] == "='Q3 plan'!A3*2"
    assert got["values"][data_id]["A1"] == 20

    bad = edit(client, wb["id"], [{"op": "set", "sheet": "Nope", "cells": {"A1": "1"}}])
    assert bad.status_code == 400 and "No sheet" in bad.json()["detail"]
    assert edit(client, wb["id"], [{"op": "delete_sheet", "sheet": data_id},
                                   {"op": "delete_sheet", "sheet": sid}]).status_code == 400  # fmt: skip
    assert edit(client, "missing", []).status_code == 404


def test_edits_from_two_places_both_land(client):
    wb = new(client)
    sid = wb["data"]["sheets"][0]["id"]
    edit(client, wb["id"], [{"op": "set", "sheet": sid, "cells": {"A1": "1"}}])
    edit(client, wb["id"], [{"op": "set", "sheet": sid, "cells": {"B1": "2"}}], client="tab-2")
    got = client.get(f"/api/workbooks/{wb['id']}", headers=AUTH).json()
    assert got["data"]["sheets"][0]["cells"] == {"A1": "1", "B1": "2"} and got["version"] == 3


def test_history_list_and_trash(client):
    wb = new(client)
    sid = wb["data"]["sheets"][0]["id"]
    edit(client, wb["id"], [{"op": "set", "sheet": sid, "cells": {"A1": "first"}}])
    edit(client, wb["id"], [{"op": "set", "sheet": sid, "cells": {"A1": "second"}}])
    revs = client.get(f"/api/workbooks/{wb['id']}/revisions", headers=AUTH).json()
    assert len(revs) == 1
    client.app.state.books.edit(wb["id"], [{"op": "set", "sheet": sid, "cells": {"A1": "amy"}}],
                                author="amy", note="Amy", new_revision=True)  # fmt: skip
    revs = client.get(f"/api/workbooks/{wb['id']}/revisions", headers=AUTH).json()
    assert [r["author"] for r in revs] == ["amy", "you"]
    old = client.get(f"/api/workbooks/{wb['id']}/revisions/{revs[1]['id']}", headers=AUTH).json()
    assert (
        old["data"]["sheets"][0]["cells"]["A1"] == "second" and old["values"][sid]["A1"] == "second"
    )
    back = client.post(f"/api/workbooks/{wb['id']}/revisions/{revs[1]['id']}/restore", headers=AUTH)
    assert back.json()["data"]["sheets"][0]["cells"]["A1"] == "second"

    found = client.get("/api/workbooks?q=second", headers=AUTH).json()
    assert [w["id"] for w in found] == [wb["id"]]
    assert client.delete(f"/api/workbooks/{wb['id']}", headers=AUTH).status_code == 204
    assert client.get(f"/api/workbooks/{wb['id']}", headers=AUTH).status_code == 404
    assert [w["id"] for w in client.get("/api/workbooks?trash=true", headers=AUTH).json()] == [
        wb["id"]
    ]
    assert client.post(f"/api/workbooks/{wb['id']}/restore", headers=AUTH).status_code == 200
    client.delete(f"/api/workbooks/{wb['id']}", headers=AUTH)
    assert client.delete(f"/api/workbooks/{wb['id']}?forever=true", headers=AUTH).status_code == 204
    assert client.get("/api/workbooks?trash=true", headers=AUTH).json() == []


def test_key_required(client):
    assert client.get("/api/workbooks").status_code == 401
    assert client.get("/health").status_code == 200


def test_xlsx_round_trip(client):
    x = Workbook()
    ws = x.active
    ws.title = "Costs"
    ws["A1"], ws["B1"] = "Item", "Cost"
    ws["A1"].font = Font(bold=True)
    ws["A2"], ws["B2"] = "Tea", 4.5
    ws["A3"], ws["B3"] = "Cake", 3
    ws["B4"] = "=SUM(B2:B3)"
    ws["C2"] = 0.25
    ws["C2"].number_format = "0%"
    ws.column_dimensions["A"].width = 20
    out = io.BytesIO()
    x.save(out)
    resp = client.post("/api/import", headers=AUTH,
                       files={"file": ("costs.xlsx", out.getvalue(), "application/x")})  # fmt: skip
    assert resp.status_code == 201
    wb = resp.json()
    sheet = wb["data"]["sheets"][0]
    assert wb["title"] == "costs" and sheet["name"] == "Costs"
    assert wb["values"][sheet["id"]]["B4"] == 7.5
    assert sheet["styles"]["A1"] == {"b": True} and sheet["styles"]["C2"] == {"nf": "percent"}
    assert sheet["widths"]["A"] > 100

    back = client.get(f"/api/workbooks/{wb['id']}/export?format=xlsx", headers=AUTH)
    assert (
        back.status_code == 200 and 'filename="costs.xlsx"' in back.headers["content-disposition"]
    )
    again = load_workbook(io.BytesIO(back.content))["Costs"]
    assert again["B4"].value == "=SUM(B2:B3)" and again["B2"].value == 4.5
    assert again["A1"].font.b and again["C2"].number_format == "0.00%"

    csv = client.get(f"/api/workbooks/{wb['id']}/export?format=csv", headers=AUTH).text
    assert csv.splitlines()[:4] == ["Item,Cost,", "Tea,4.5,0.25", "Cake,3,", ",7.5,"]


def test_csv_import_and_bad_files(client):
    resp = client.post("/api/import", headers=AUTH,
                       files={"file": ("people.csv", b"name;age\nAnn;31\nBo;27\n", "text/csv")})  # fmt: skip
    wb = resp.json()
    assert wb["data"]["sheets"][0]["cells"] == {"A1": "name", "B1": "age", "A2": "Ann", "B2": "31",
                                                 "A3": "Bo", "B3": "27"}  # fmt: skip
    bad = client.post("/api/import", headers=AUTH, files={"file": ("x.xlsx", b"nope", "a/b")})
    assert bad.status_code == 400 and "Excel" in bad.json()["detail"]
    assert client.post("/api/import", headers=AUTH,
                       files={"file": ("x.pdf", b"%PDF", "a/b")}).status_code == 400  # fmt: skip


def test_the_workbook_list_sorts_like_home(client, mcp):
    for title in ("banana", "Apple", "cherry"):
        client.post("/api/workbooks", json={"title": title}, headers=AUTH)

    def titles(q):
        return [w["title"] for w in client.get(f"/api/workbooks?{q}", headers=AUTH).json()]

    assert titles("") == ["cherry", "Apple", "banana"]
    assert titles("sort=name") == ["Apple", "banana", "cherry"]
    assert titles("sort=name&dir=desc") == ["cherry", "banana", "Apple"]
    assert titles("sort=updated&dir=asc") == ["banana", "Apple", "cherry"]
    assert client.get("/api/workbooks?sort=colour", headers=AUTH).status_code == 400
    text, err = mcp.call("list_workbooks", sort="name")
    assert not err and text.index('"Apple"') < text.index('"banana"') < text.index('"cherry"')
    _, err = mcp.call("list_workbooks", sort="colour")
    assert err
