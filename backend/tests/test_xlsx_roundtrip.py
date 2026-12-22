"""Everything a sheet holds survives .xlsx both ways, and Excel's own rules are read on import
(conditional formats, validation, custom formats, borders, colors, charts)."""

import io

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule, DataBarRule, Rule
from openpyxl.styles import Border, Font, PatternFill, Side
from openpyxl.styles.differential import DifferentialStyle
from openpyxl.worksheet.datavalidation import DataValidation

from app import book, files


def full_book() -> dict:
    data = book.new_book(["Data"])
    ops = [
        {"op": "set", "sheet": "Data", "cells": {
            "A1": "Region", "B1": "Sales", "C1": "Cost", "D1": "Status", "E1": "When",
            "A2": "North", "B2": "120", "C2": "80", "D2": "Open", "E2": "2026-03-01",
            "A3": "South", "B3": "95.5", "C3": "60", "D3": "Done", "E3": "2026-03-02",
            "A4": "East", "B4": "40", "C4": "55", "D4": "Open", "E4": "2026-03-03",
            "B5": "=SUM(B2:B4)", "C5": "=SUM(C2:C4)", "G1": "Open", "G2": "Done", "G3": "Late",
            "F1": "Weight", "F2": "12.5"}},
        {"op": "style", "sheet": "Data", "cells": {
            "A1": {"b": True, "bg": "#fff3c4", "color": "#1f2937",
                   "bd": {"t": "thin", "r": "thin", "b": "double", "l": "thin"}},
            "B2": {"nf": "custom", "fmt": '#,##0.0" kg"'},
            "C2": {"nf": "currency", "bd": {"b": "dashed"}, "bdc": "#e34948"},
            "E2": {"nf": "custom", "fmt": "d mmm yyyy"},
            "F2": {"nf": "custom", "fmt": "0.00E+00", "i": True}}},
        {"op": "merge", "sheet": "Data", "range": "A7:C7"},
        {"op": "set", "sheet": "Data", "cells": {"A7": "Notes"}},
        {"op": "freeze", "sheet": "Data", "rows": 1, "cols": 0},
        {"op": "set_filter", "sheet": "Data", "range": "A1:E4", "criteria": {}},
        {"op": "add_cf", "sheet": "Data", "rule": {"range": "B2:B4", "type": "greater_equal",
                                                   "value": 95, "style": {"bg": "#1baf7a"}}},
        {"op": "add_cf", "sheet": "Data", "rule": {"range": "C2:C4", "type": "not_between",
                                                   "value": 50, "value2": 70}},
        {"op": "add_cf", "sheet": "Data", "rule": {"range": "D2:D4", "type": "text_contains",
                                                   "value": "Op", "style": {"color": "#e34948", "b": True}}},
        {"op": "add_cf", "sheet": "Data", "rule": {"range": "A2:A4", "type": "blank"}},
        {"op": "add_cf", "sheet": "Data", "rule": {"range": "C2:C4", "type": "color_scale"}},
        {"op": "add_validation", "sheet": "Data", "rule": {"range": "D2:D10", "type": "list",
                                                           "source": "G1:G3"}},
        {"op": "add_validation", "sheet": "Data", "rule": {"range": "A2:A10", "type": "list",
                                                           "items": ["North", "South", "East", "West"],
                                                           "reject": False}},
        {"op": "add_validation", "sheet": "Data", "rule": {"range": "B2:B10", "type": "number",
                                                           "op": "greater_equal", "value": 0,
                                                           "message": "Sales can't be negative."}},
        {"op": "add_validation", "sheet": "Data", "rule": {"range": "E2:E10", "type": "date",
                                                           "op": "between", "value": "2026-01-01",
                                                           "value2": "2026-12-31"}},
        {"op": "add_chart", "sheet": "Data", "chart": {"type": "bar", "range": "A1:C4",
                                                       "title": "Sales and cost", "anchor": "I2"}},
        {"op": "add_chart", "sheet": "Data", "chart": {"type": "line", "range": "A1:B4",
                                                       "anchor": "I20"}},
    ]  # fmt: skip
    return book.apply(data, ops)


def test_everything_survives_an_xlsx_round_trip():
    data = full_book()
    blob = files.export_xlsx(data)
    notes: list[str] = []
    _, back = files.import_file("round.xlsx", blob, notes)
    assert notes == []
    s, b = data["sheets"][0], back["sheets"][0]
    assert b["cells"] == s["cells"]
    for a, st in s["styles"].items():
        assert b["styles"].get(a) == st, a
    assert b["merges"] == s["merges"] and b["freeze"] == s["freeze"]
    assert b["filter"] == {"range": "A1:E4", "criteria": {}}

    def strip(rules):
        return sorted(
            ({k: v for k, v in r.items() if k != "id"} for r in rules), key=lambda r: repr(r)
        )

    assert [r["type"] for r in b["cf"]] == [r["type"] for r in s["cf"]]
    assert strip(b["cf"]) == strip(s["cf"])
    assert strip(b["validation"]) == strip(s["validation"])
    assert strip(b["charts"]) == strip(s["charts"])
    assert book.values(back)[b["id"]] == book.values(data)[s["id"]]


def test_excel_rules_are_read_on_import():
    wb = Workbook()
    ws = wb.active
    ws.title = "S"
    for r in range(1, 6):
        ws.cell(r, 1, r * 10)
    red = PatternFill(fill_type="solid", start_color="FFE34948", end_color="FFE34948")
    ws.conditional_formatting.add("A1:A5", CellIsRule(operator="lessThan", formula=["25"],
                                                      fill=red))  # fmt: skip
    ws.conditional_formatting.add("A1:A5", CellIsRule(operator="between", formula=['"a"', '"m"'],
                                                      font=Font(bold=True)))  # fmt: skip
    ws.conditional_formatting.add("B1:B5", ColorScaleRule(
        start_type="min", start_color="FFF8696B", mid_type="percentile", mid_value=50,
        mid_color="FFFFEB84", end_type="max", end_color="FF63BE7B"))  # fmt: skip
    ws.conditional_formatting.add("C1:C5", Rule(type="containsText", operator="containsText",
                                                text="late", dxf=DifferentialStyle(fill=red)))  # fmt: skip
    ws.conditional_formatting.add("A1:A5", DataBarRule(start_type="min", end_type="max",
                                                       color="FF638EC6"))  # fmt: skip
    dv = DataValidation(type="whole", operator="between", formula1="1", formula2="10",
                        showErrorMessage=True, error="1 to 10, please")  # fmt: skip
    dv.add("D1:D5")
    ws.add_data_validation(dv)
    ws["E1"] = 1234.5
    ws["E1"].number_format = "[Blue]#,##0.00;[Red]-#,##0.00"
    ws["E1"].border = Border(left=Side(style="medium"), bottom=Side(style="hair", color="FF00FF00"))
    out = io.BytesIO()
    wb.save(out)
    notes: list[str] = []
    _, data = files.import_file("x.xlsx", out.getvalue(), notes)
    sheet = data["sheets"][0]
    sheet["cf"].reverse()
    kinds = [(r["range"], r["type"]) for r in sheet["cf"]]
    assert kinds == [("A1:A5", "less"), ("A1:A5", "between"), ("B1:B5", "color_scale"),
                     ("C1:C5", "text_contains")]  # fmt: skip
    assert sheet["cf"][0]["value"] == 25 and sheet["cf"][0]["style"]["bg"] == "#e34948"
    assert sheet["cf"][1]["value"] == "a" and sheet["cf"][1]["style"] == {"b": True}
    assert sheet["cf"][2]["low"] == "#f8696b" and sheet["cf"][2]["high"] == "#63be7b"
    assert notes == ["S: 1 conditional format(s) of a kind Sheets doesn't have"]
    assert sheet["validation"][0] | {"id": ""} == {
        "id": "", "range": "D1:D5", "type": "whole", "op": "between", "value": 1, "value2": 10,
        "reject": True, "message": "1 to 10, please"}  # fmt: skip
    st = sheet["styles"]["E1"]
    assert st["nf"] == "custom" and st["fmt"] == "[Blue]#,##0.00;[Red]-#,##0.00"
    assert st["bd"] == {"b": "thin", "l": "medium"}
    assert book.shown(1234.5, st) == "1,234.50" and book.shown(-2, st) == "-2.00"


def test_rejecting_rules_refuse_input_and_flags_dont():
    data = full_book()
    with pytest.raises(book.BookError, match="D3 takes one of: Open, Done, Late"):
        book.apply(data, [{"op": "set", "sheet": "Data", "cells": {"D3": "Maybe"}}])
    with pytest.raises(book.BookError, match="Sales can't be negative"):
        book.apply(data, [{"op": "set", "sheet": "Data", "cells": {"B3": "-4"}}])
    with pytest.raises(book.BookError, match="E3 takes a date between"):
        book.apply(data, [{"op": "set", "sheet": "Data", "cells": {"E3": "2027-01-05"}}])
    ok = book.apply(data, [{"op": "set", "sheet": "Data", "cells": {
        "D3": "late", "A3": "Atlantis", "B3": "=B2*2", "E3": "2026-07-04", "D4": ""}}])  # fmt: skip
    assert ok["sheets"][0]["cells"]["A3"] == "Atlantis"
    assert book.problem(ok, ok["sheets"][0], "A3", "Atlantis") == (
        "A3 takes one of: North, South, East, West."
    )


def test_borders_merge_by_side_and_custom_formats_show():
    data = book.apply(book.new_book(["S"]), [
        {"op": "style", "sheet": "S", "cells": {"A1": {"bd": {"t": "thin"}, "nf": "custom",
                                                      "fmt": '0.0 "kg"'}}},
        {"op": "style", "sheet": "S", "cells": {"A1": {"bd": {"b": "thick"}}}},
    ])  # fmt: skip
    assert data["sheets"][0]["styles"]["A1"] == {"nf": "custom", "fmt": '0.0 "kg"',
                                                 "bd": {"t": "thin", "b": "thick"}}  # fmt: skip
    data = book.apply(data, [{"op": "style", "sheet": "S",
                              "cells": {"A1": {"bd": {"t": None}, "nf": "percent"}}}])  # fmt: skip
    assert data["sheets"][0]["styles"]["A1"] == {"nf": "percent", "bd": {"b": "thick"}}
    assert book.shown(12, {"nf": "custom", "fmt": '0.0 "kg"'}) == "12.0 kg"


def test_inserting_rows_moves_validation_and_its_source():
    data = full_book()
    data = book.apply(data, [{"op": "insert_rows", "sheet": "Data", "at": 0, "count": 2}])
    rules = {r["type"] + r.get("source", ""): r["range"] for r in data["sheets"][0]["validation"]}
    assert rules["listG3:G5"] == "D4:D12"
    data = book.apply(data, [{"op": "rename_sheet", "sheet": "Data", "name": "Main"},
                             {"op": "add_sheet", "name": "Lists"},
                             {"op": "add_validation", "sheet": "Main", "rule": {
                                 "range": "H1:H3", "type": "list", "source": "Main!G3:G5"}}])  # fmt: skip
    data = book.apply(data, [{"op": "rename_sheet", "sheet": "Main", "name": "Top"}])
    assert data["sheets"][0]["validation"][-1]["source"] == "Top!G3:G5"
    with pytest.raises(book.BookError):
        book.apply(data, [{"op": "set", "sheet": "Top", "cells": {"H1": "Nope"}}])


def test_import_lists_what_was_left_out(client):
    from tests.conftest import AUTH

    wb = Workbook()
    wb.active["A1"] = 5
    wb.active.conditional_formatting.add("A1:A3", DataBarRule(start_type="min", end_type="max",
                                                              color="FF638EC6"))  # fmt: skip
    out = io.BytesIO()
    wb.save(out)
    resp = client.post("/api/import", headers=AUTH,
                       files={"file": ("bars.xlsx", out.getvalue())})  # fmt: skip
    assert resp.status_code == 201
    assert resp.json()["left_out"] == [
        "Sheet: 1 conditional format(s) of a kind Sheets doesn't have"
    ]
    back = load_workbook(io.BytesIO(files.export_xlsx(full_book())))
    assert len(back["Data"]._charts) == 2
