"""Amy's tools over MCP: the protocol, and each tool against real workbooks."""

from tests.conftest import AUTH


def test_protocol(client, mcp):
    init = mcp.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "t", "version": "1"}}).json()  # fmt: skip
    assert init["result"]["serverInfo"]["name"] == "Sheets"
    tools = {t["name"]: t for t in mcp.rpc("tools/list").json()["result"]["tools"]}
    assert set(tools) == {"list_workbooks", "read_sheet", "create_workbook", "write_cells",
                          "set_cells", "clear_range", "format_cells", "add_sheet", "rename_sheet",
                          "delete_sheet", "rename_workbook", "calculate", "delete_workbook",
                          "insert_rows", "delete_rows", "insert_columns", "delete_columns",
                          "sort_range", "set_filter", "clear_filter", "freeze_panes", "merge_cells",
                          "add_conditional_format", "clear_conditional_formats", "add_chart",
                          "add_validation", "clear_validation",
                          "list_charts", "delete_chart"}  # fmt: skip
    assert tools["read_sheet"]["annotations"]["readOnlyHint"] is True
    assert tools["calculate"]["annotations"]["readOnlyHint"] is True
    assert tools["write_cells"]["annotations"]["destructiveHint"] is False
    assert tools["delete_workbook"]["annotations"]["destructiveHint"] is True
    assert (
        client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    )
    evil = mcp.rpc("ping", headers={"Origin": "http://evil.example"})
    assert evil.status_code == 403


def test_amy_builds_and_reads_a_budget(client, mcp):
    text, err = mcp.call("create_workbook", title="Trip budget", sheets=[{
        "name": "Costs",
        "rows": [["Item", "Cost", "People"], ["Hotel", 600, 3], ["Food", 240.5, 3],
                 ["Total", "=SUM(B2:B3)", None], ["Each", "=B4/C2", None]],
    }])  # fmt: skip
    assert not err and 'Created "Trip budget"' in text

    text, err = mcp.call("read_sheet", workbook="Trip budget")
    assert not err
    assert '"Costs" (A1:C5)' in text
    assert "| | A | B | C |" in text and "| 4 | Total | 840.5 |  |" in text
    assert "| 5 | Each | 280.1666667 |  |" in text
    assert "B4: =SUM(B2:B3)" in text

    text, err = mcp.call("set_cells", workbook="Trip budget", sheet="Costs",
                         cells={"D1": "Share", "D2": "=B2/$B$4", "B6": "=nope(1)"})  # fmt: skip
    assert not err and "D2 = 0.7138607971" in text and "Errors in B6" in text

    text, err = mcp.call("write_cells", workbook="Trip budget", sheet="Costs", start="A8",
                         rows=[["Flights", 900]], bold_first_row=True)  # fmt: skip
    assert not err and "A8 to B8" in text

    _, err = mcp.call("format_cells", workbook="Trip budget", sheet="Costs", range="D2:D3",
                      number_format="percent")  # fmt: skip
    assert not err
    text, _ = mcp.call("read_sheet", workbook="Trip budget", range="D1:D3")
    assert "71.39%" in text

    text, err = mcp.call("calculate", workbook="Trip budget", formula="=AVERAGE(Costs!B2:B3)")
    assert not err and text.endswith("= 420.25")
    text, _ = mcp.call("calculate", workbook="Trip budget", formula="=1/0")
    assert "#DIV/0!" in text

    _, err = mcp.call("clear_range", workbook="Trip budget", range="A8:B8")
    assert not err

    wb = client.get("/api/workbooks", headers=AUTH).json()[0]
    revs = client.get(f"/api/workbooks/{wb['id']}/revisions", headers=AUTH).json()
    assert {r["author"] for r in revs} == {"amy"} and len(revs) == 5


def test_sheets_and_titles(client, mcp):
    mcp.call("create_workbook", title="Sales")
    _, err = mcp.call("add_sheet", workbook="Sales", name="North", rows=[["Q1", 10]])
    assert not err
    _, err = mcp.call("set_cells", workbook="Sales", cells={"A1": "=North!B1*2"})
    assert not err
    text, err = mcp.call("rename_sheet", workbook="Sales", sheet="North", new_name="North region")
    assert not err
    text, _ = mcp.call("read_sheet", workbook="Sales", sheet="Sheet1")
    assert "A1: ='North region'!B1*2" in text and "| 1 | 20 |" in text
    _, err = mcp.call("delete_sheet", workbook="Sales", sheet="North region")
    assert not err
    _, err = mcp.call("rename_workbook", workbook="Sales", title="Sales 2026")
    assert not err
    text, _ = mcp.call("list_workbooks", query="2026")
    assert '"Sales 2026"' in text
    text, err = mcp.call("delete_workbook", workbook="Sales 2026")
    assert not err and "trash" in text
    text, _ = mcp.call("list_workbooks")
    assert "no workbooks" in text


def test_mistakes_come_back_as_advice(client, mcp):
    mcp.call("create_workbook", title="T")
    cases = [
        ("read_sheet", {"workbook": "Nope"}, "No workbook"),
        ("read_sheet", {"workbook": "T", "sheet": "Nope"}, 'The sheets are: "Sheet1"'),
        ("read_sheet", {"workbook": "T", "range": "lots"}, "isn't a range"),
        ("write_cells", {"workbook": "T", "rows": "abc"}, "list of lists"),
        ("write_cells", {"workbook": "T", "start": "11", "rows": [[1]]}, "isn't a cell"),
        ("set_cells", {"workbook": "T", "cells": {"XYZ1": 1}}, "isn't a cell"),
        ("format_cells", {"workbook": "T", "range": "A1"}, "Say what to change"),
        ("format_cells", {"workbook": "T", "range": "A1", "number_format": "fancy"}, "one of"),
        ("add_sheet", {"workbook": "T", "name": "Sheet1"}, "already a sheet"),
        ("add_sheet", {"workbook": "T", "name": "a/b"}, "without"),
        ("delete_sheet", {"workbook": "T", "sheet": "Sheet1"}, "at least one sheet"),
        ("calculate", {"workbook": "T", "formula": " = "}, "Give a formula"),
    ]
    for tool, args, advice in cases:
        text, err = mcp.call(tool, **args)
        assert err and advice in text, (tool, args, text)


def test_amy_limits_input_formats_and_draws_borders(client, mcp):
    _, err = mcp.call("create_workbook", title="Orders", sheets=[{
        "name": "Orders", "rows": [["Item", "Qty", "Status", "Weight"], ["Pens", 3, "Open", 2.5]]},
        {"name": "Lists", "rows": [["Open"], ["Shipped"], ["Late"]]}])  # fmt: skip
    assert not err
    text, err = mcp.call("add_validation", workbook="Orders", sheet="Orders", range="C2:C50",
                         type="list", source="Lists!A1:A3")  # fmt: skip
    assert not err and "one of: Open, Shipped, Late" in text and "refused" in text
    text, err = mcp.call("add_validation", workbook="Orders", sheet="Orders", range="B2:B50",
                         type="whole", op="greater", value=0, reject=False)  # fmt: skip
    assert not err and "flagged" in text
    text, err = mcp.call("set_cells", workbook="Orders", sheet="Orders", cells={"C3": "Lost"})
    assert err and "C3 takes one of: Open, Shipped, Late" in text
    _, err = mcp.call(
        "set_cells", workbook="Orders", sheet="Orders", cells={"C3": "late", "B3": "-1"}
    )
    assert not err
    _, err = mcp.call("format_cells", workbook="Orders", sheet="Orders", range="D2",
                      number_format='0.0 "kg"', background="#fff3c4")  # fmt: skip
    assert not err
    _, err = mcp.call("format_cells", workbook="Orders", sheet="Orders", range="A1:D2",
                      borders="outer", border_line="medium")  # fmt: skip
    assert not err
    text, _ = mcp.call("read_sheet", workbook="Orders", sheet="Orders")
    assert "2.5 kg" in text
    assert "C2:C50 takes one of: Open, Shipped, Late (refuses anything else)" in text
    assert "B2:B50 takes a whole number more than 0 (flags anything else)" in text
    wb = client.get("/api/workbooks", headers={"Authorization": "Bearer test-key"}).json()
    wb_id = next(w["id"] for w in (wb if isinstance(wb, list) else wb["workbooks"]))
    data = client.get(
        f"/api/workbooks/{wb_id}", headers={"Authorization": "Bearer test-key"}
    ).json()
    styles = data["data"]["sheets"][0]["styles"]
    assert styles["A1"]["bd"] == {"t": "medium", "l": "medium"}
    assert styles["D2"] == {"nf": "custom", "fmt": '0.0 "kg"', "bg": "#fff3c4",
                            "bd": {"r": "medium", "b": "medium"}}  # fmt: skip
    _, err = mcp.call("clear_validation", workbook="Orders", sheet="Orders", range="C2")
    _, err = mcp.call("set_cells", workbook="Orders", sheet="Orders", cells={"C3": "Lost"})
    assert not err
