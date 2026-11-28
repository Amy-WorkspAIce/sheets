"""v0.2: charts on sheets, AI inside the grid (against a fake AI Platform), and Amy's new
tools."""

import io
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import sheetcharts
from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH, Mcp

AI_URL = "http://ai-platform:8484"


class FakeAI:
    """The AI Platform's /v1: one chat model, and replies streamed from a script."""

    def __init__(self):
        self.replies: list[str] = []
        self.requests: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization") != "Bearer ai-key":
            return httpx.Response(401)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "ollama/qwen3:8b", "capability": "chat"},
                                                      {"id": "ollama/nomic-embed-text", "capability": "chat"}]})  # fmt: skip
        if request.url.path == "/v1/chat/completions":
            body = json.loads(request.content)
            self.requests.append(body)
            reply = self.replies.pop(0) if self.replies else "OK"
            text = "".join(f"data: {json.dumps({'choices': [{'delta': {'content': reply[i:i + 9]}}]})}\n\n"
                           for i in range(0, len(reply), 9))  # fmt: skip
            return httpx.Response(
                200, text=text + "data: [DONE]\n\n", headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(404)


@pytest.fixture
def ai():
    return FakeAI()


@pytest.fixture
def ai_client(tmp_path, ai):
    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "none",
                        ai_url=AI_URL, ai_key="ai-key")  # fmt: skip
    http = httpx.AsyncClient(transport=httpx.MockTransport(ai.handle))
    with TestClient(create_app(settings, http=http)) as c:
        yield c


def workbook(c, cells: dict) -> tuple[str, str]:
    wb = c.post("/api/workbooks", headers=AUTH, json={"title": "Sales"}).json()
    sid = wb["data"]["sheets"][0]["id"]
    c.patch(
        f"/api/workbooks/{wb['id']}",
        headers=AUTH,
        json={"ops": [{"op": "set", "sheet": sid, "cells": cells}]},
    )
    return wb["id"], sid


SALES = {"A1": "Month", "B1": "North", "C1": "South", "A2": "Jan", "B2": "10", "C2": "7",
         "A3": "Feb", "B3": "14", "C3": "9", "A4": "Mar", "B4": "=B3+5", "C4": "11"}  # fmt: skip


def test_chart_data_and_picture(client):
    wb_id, sid = workbook(client, SALES)
    resp = client.patch(f"/api/workbooks/{wb_id}", headers=AUTH, json={"ops": [
        {"op": "add_chart", "sheet": sid, "chart": {"id": "c1", "type": "line", "range": "A1:C4", "title": "Sales"}}]})  # fmt: skip
    chart = resp.json()["data"]["sheets"][0]["charts"][0]
    assert chart["anchor"] == "E1" and chart["src"].startswith(f"/charts/{wb_id}/c1/")

    spec = {k: v for k, v in chart.items() if k != "src"}
    vals = resp.json()["values"][sid]
    assert sheetcharts.data(spec, vals) == (["Jan", "Feb", "Mar"], [
        {"name": "North", "values": [10.0, 14.0, 19.0]}, {"name": "South", "values": [7.0, 9.0, 11.0]}])  # fmt: skip
    assert sheetcharts.data({**spec, "series_in": "rows"}, vals)[0] == ["North", "South"]

    # The picture loads without the key (an <img> can't send it), but only at its signed address.
    png = client.get(chart["src"])
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(png.content)).size[0] > 500
    etag = png.headers["etag"]
    assert client.get(chart["src"], headers={"If-None-Match": etag}).status_code == 304
    assert client.get(f"/charts/{wb_id}/c1/{'0' * 32}.png").status_code == 404

    # New data, new picture.
    client.patch(
        f"/api/workbooks/{wb_id}",
        headers=AUTH,
        json={"ops": [{"op": "set", "sheet": sid, "cells": {"B2": "99"}}]},
    )
    assert client.get(chart["src"], headers={"If-None-Match": etag}).status_code == 200

    # A chart over empty cells still draws (a message instead of a chart).
    client.patch(f"/api/workbooks/{wb_id}", headers=AUTH, json={"ops": [
        {"op": "update_chart", "sheet": sid, "id": "c1", "chart": {"range": "H1:J5"}}]})  # fmt: skip
    assert client.get(chart["src"]).status_code == 200
    bad = client.patch(f"/api/workbooks/{wb_id}", headers=AUTH, json={"ops": [
        {"op": "add_chart", "sheet": sid, "chart": {"type": "radar", "range": "A1:B2"}}]})  # fmt: skip
    assert bad.status_code == 400


def test_ai_settings_and_features(ai_client, ai):
    c = ai_client
    assert c.get("/api/ai/models", headers=AUTH).json() == [{"id": "ollama/qwen3:8b"}]
    assert c.get("/api/settings", headers=AUTH).json() == {"ai_model": None, "ai": True}
    assert (
        c.put("/api/settings", headers=AUTH, json={"ai_model": "ollama/other"}).json()["ai_model"]
        == "ollama/other"
    )
    wb_id, sid = workbook(c, SALES)

    ai.replies = ["North sold 43 in total."]
    ans = c.post(
        "/api/ai/ask",
        headers=AUTH,
        json={"workbook": wb_id, "range": "B2:B4", "question": "Total north?"},
    )
    assert ans.json() == {"answer": "North sold 43 in total."}
    prompt = ai.requests[-1]["messages"][-1]["content"]
    assert ai.requests[-1]["model"] == "ollama/other"
    assert "The selection (B2:B4)" in prompt and "| 4 | Mar | 19 (=B3+5) | 11 |" in prompt

    ai.replies = ["Adds 5 to February."]
    ans = c.post("/api/ai/explain", headers=AUTH, json={"workbook": wb_id, "cell": "B4"}).json()
    assert (
        ans["answer"] == "Adds 5 to February."
        and "=B3+5" in ai.requests[-1]["messages"][-1]["content"]
    )
    assert (
        c.post("/api/ai/explain", headers=AUTH, json={"workbook": wb_id, "cell": "A1"}).status_code
        == 502
    )

    ai.replies = ['Sure: ["Winter", "Winter", "Spring"]']
    filled = c.post("/api/ai/fill", headers=AUTH, json={"workbook": wb_id, "range": "D2:D4",
                                                         "instruction": "Season of the month"}).json()  # fmt: skip
    assert filled == {"cells": {"D2": "Winter", "D3": "Winter", "D4": "Spring"}}
    sent = ai.requests[-1]["messages"][-1]["content"]
    assert '{"Month": "Jan", "North": "10", "South": "7"}' in sent
    ai.replies = ['["only one"]']
    bad = c.post(
        "/api/ai/fill", headers=AUTH, json={"workbook": wb_id, "range": "D2:D4", "instruction": "x"}
    )
    assert bad.status_code == 502 and "one value per row" in bad.json()["detail"]
    assert (
        c.post(
            "/api/ai/fill",
            headers=AUTH,
            json={"workbook": wb_id, "range": "D2:E4", "instruction": "x"},
        ).status_code
        == 502
    )


def test_ai_without_a_platform(client):
    assert client.get("/api/ai/models", headers=AUTH).status_code == 503
    assert client.get("/api/settings", headers=AUTH).json()["ai"] is False


def test_amy_reshapes_a_sheet(client, mcp: Mcp):
    mcp.call("create_workbook", title="Q", sheets=[{"name": "S", "rows": [
        ["Region", "Sales"], ["North", 10], ["South", 30], ["East", 20], ["Total", "=SUM(B2:B4)"]]}])  # fmt: skip
    text, err = mcp.call("insert_rows", workbook="Q", row=3, count=1)
    assert not err and "before row 3" in text
    text, _ = mcp.call("read_sheet", workbook="Q")
    assert "B6: =SUM(B2:B5)" in text
    _, err = mcp.call("delete_columns", workbook="Q", column="C")
    assert not err
    text, err = mcp.call("sort_range", workbook="Q", range="A1:B5", has_header=True,
                         by=[{"column": "B", "descending": True}])  # fmt: skip
    assert not err
    text, _ = mcp.call("read_sheet", workbook="Q", range="A2:B2")
    assert "| 2 | South | 30 |" in text
    text, err = mcp.call(
        "set_filter",
        workbook="Q",
        range="A1:B5",
        conditions=[{"column": "B", "op": ">", "value": 15}],
    )
    assert not err and "hides 2 row(s)" in text
    text, _ = mcp.call("read_sheet", workbook="Q")
    assert "filter on A1:B5 hides 2 row(s)" in text
    _, err = mcp.call("clear_filter", workbook="Q")
    assert not err
    _, err = mcp.call("freeze_panes", workbook="Q", rows=1)
    assert not err
    _, err = mcp.call("merge_cells", workbook="Q", range="C1:D1")
    assert not err
    _, err = mcp.call(
        "add_conditional_format",
        workbook="Q",
        range="B2:B5",
        type="greater",
        value=15,
        background="#1baf7a",
    )
    assert not err
    text, err = mcp.call("add_conditional_format", workbook="Q", range="B2:B5", type="greater")
    assert err and "needs a value" in text
    text, err = mcp.call("add_chart", workbook="Q", range="A1:B5", type="bar", title="Sales")
    assert not err and "series Sales" in text and "4 label(s)" in text
    text, _ = mcp.call("list_charts", workbook="Q")
    cid = text.split("id ")[1].split(":")[0]
    text, _ = mcp.call("read_sheet", workbook="Q")
    assert (
        "frozen: 1 row(s)" in text and "merged: C1:D1" in text and 'charts: "Sales" (A1:B5)' in text
    )
    _, err = mcp.call("delete_chart", workbook="Q", chart=cid)
    assert not err
    text, err = mcp.call("delete_chart", workbook="Q", chart="nope")
    assert err and "list_charts" in text
    text, err = mcp.call("insert_rows", workbook="Q", row=0)
    assert err and "row number" in text
