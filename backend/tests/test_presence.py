"""v0.12: live cursors. Open grids say where their selection is; others hear it as events."""

from app.service import Events, Presence
from tests.conftest import AUTH


def test_presence_api_round_trip(client):
    wb = client.post("/api/workbooks", json={"title": "P"}, headers=AUTH).json()
    url = f"/api/workbooks/{wb['id']}/presence"
    assert client.get(url, headers=AUTH).json() == []
    spot = {"client": "tab1", "sheet": wb["data"]["sheets"][0]["id"], "range": "B2:C4"}
    assert client.post(url, json=spot, headers=AUTH).status_code == 204
    here = client.get(url, headers=AUTH).json()
    assert here == [{"client": "tab1", "name": "you", "sheet": spot["sheet"], "range": "B2:C4",
                     "editing": False}]  # fmt: skip
    client.post(url, json={"client": "tab1", "gone": True}, headers=AUTH)
    assert client.get(url, headers=AUTH).json() == []
    assert client.post("/api/workbooks/nope/presence", json=spot, headers=AUTH).status_code == 404


def test_presence_events_reach_the_shared_stream_only_on_change():
    events = Events()
    one, everyone = events.subscribe("wb1"), events.subscribe("*")
    p = Presence(events)
    p.update("wb1", "t1", "ana", {"sheet": "s", "range": "A1", "editing": False})
    p.update("wb1", "t1", "ana", {"sheet": "s", "range": "A1", "editing": False})
    p.update("wb1", "t1", "ana", {"sheet": "s", "range": "A2", "editing": True})
    p.update("wb1", "t1", "ana", None)
    got = [one.get_nowait() for _ in range(one.qsize())]
    assert [e.get("range") for e in got] == ["A1", "A2", None]
    assert got[-1]["gone"]
    assert [e.get("range") for e in [everyone.get_nowait() for _ in range(everyone.qsize())]] == [
        "A1",
        "A2",
        None,
    ]


def test_presence_forgets_tabs_that_stop_checking_in(monkeypatch):
    events = Events()
    q = events.subscribe("wb1")
    p = Presence(events)
    p.update("wb1", "t1", "ana", {"sheet": "s", "range": "A1", "editing": False})
    p.open["wb1"]["t1"]["seen"] -= Presence.TTL + 1
    assert p.here("wb1") == []
    events_seen = [q.get_nowait() for _ in range(q.qsize())]
    assert events_seen[-1] == {"workbook": "wb1", "type": "presence", "client": "t1", "gone": True}
