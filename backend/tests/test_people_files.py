"""Signing in through the hub, and the files API for Home (ADR-0017)."""

import time

import pytest
from amy_common.identity import sign_token
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH

SECRET = "hub-secret"  # noqa: S105


@pytest.fixture
def hub(tmp_path):
    settings = Settings(data_dir=tmp_path, api_key="test-key", hub_secret=SECRET,
                        static_dir=tmp_path / "no-static")  # fmt: skip
    with TestClient(create_app(settings)) as c:
        yield c


def test_sign_in_and_files(hub):
    now = time.time()
    t = sign_token(SECRET, {"name": "sam", "role": "member", "aud": "sheets", "jti": "1",
                            "exp": now + 60})  # fmt: skip
    r = hub.post("/api/auth/hub", json={"token": t})
    assert r.status_code == 200
    sam = {"Authorization": f"Bearer {r.json()['session']}"}
    made = hub.post("/api/workbooks", headers=sam, json={"title": "Budget"})
    assert made.status_code in (200, 201), made.text
    item_id = made.json()["id"]
    access = sign_token(SECRET, {"kind": "access", "name": "kim", "role": "member", "aud": "sheets",
                                 "iat": int(now), "exp": int(now) + 300})  # fmt: skip
    kim = {"Authorization": f"Bearer {access}"}
    assert hub.get("/api/files", headers=kim).json()["items"] == []
    assert hub.get(f"/api/workbooks/{item_id}", headers=kim).status_code == 404
    assert hub.delete(f"/api/files/{item_id}", headers=kim).status_code == 404
    r = hub.put(f"/api/shares/{item_id}", headers=sam, json={"username": "kim", "role": "viewer"})
    assert r.status_code == 200
    assert hub.get(f"/api/workbooks/{item_id}", headers=kim).json()["role"] == "viewer"
    assert hub.patch(f"/api/files/{item_id}", headers=kim, json={"name": "x"}).status_code == 403
    assert hub.patch(f"/api/workbooks/{item_id}", headers=kim, json={"ops": []}).status_code == 403
    hub.put(f"/api/shares/{item_id}", headers=sam, json={"username": "kim", "role": "editor"})
    got = hub.get("/api/files?recent=1", headers=kim).json()
    assert [i["name"] for i in got["items"]] == ["Budget"] and got["folders"] == []
    assert got["items"][0]["open"] == f"/w/{item_id}"
    assert [i["name"] for i in hub.get("/api/files?q=budg", headers=kim).json()["items"]] == [
        "Budget"
    ]
    assert hub.get("/api/files?q=nothing", headers=kim).json()["items"] == []
    by_name = hub.get("/api/files?sort=name&dir=desc", headers=kim).json()
    assert by_name["sort"] == "name" and len(by_name["items"]) == 1
    r = hub.patch(f"/api/files/{item_id}", headers=kim, json={"name": "Budget 2027"})
    assert r.status_code == 200 and r.json()["name"] == "Budget 2027"
    assert hub.patch(f"/api/files/{item_id}", headers=kim, json={"folder": "x"}).status_code == 400
    assert hub.delete(f"/api/files/{item_id}", headers=kim).status_code == 204
    assert hub.get("/api/files", headers=AUTH).json()["items"] == []
    assert hub.delete(f"/api/workbooks/{item_id}?forever=1", headers=kim).status_code == 403
    assert hub.delete(f"/api/workbooks/{item_id}?forever=1", headers=sam).status_code == 204
    assert hub.get("/api/files", headers={"Authorization": "Bearer nonsense"}).status_code == 401


def test_without_a_hub_secret_only_the_key(client):
    t = sign_token(SECRET, {"name": "sam", "aud": "sheets", "jti": "1", "exp": time.time() + 60})
    assert hub_sign_in_fails(client, t)


def hub_sign_in_fails(client, t) -> bool:
    return client.post("/api/auth/hub", json={"token": t}).status_code >= 400


def test_amy_works_as_the_person(hub):
    from tests.conftest import Mcp

    now = int(time.time())

    def access(name):
        claims = {"kind": "access", "name": name, "role": "member", "aud": "sheets",
                  "iat": now, "exp": now + 300}  # fmt: skip
        return {"Authorization": f"Bearer {sign_token(SECRET, claims)}"}

    sam, kim = access("sam"), access("kim")

    def call(who, tool, **arguments):
        m = Mcp(hub)
        resp = m.rpc("tools/call", {"name": tool, "arguments": arguments}, headers=who)
        assert resp.status_code == 200, resp.text
        result = resp.json()["result"]
        return result["content"][0]["text"], result["isError"]

    text, err = call(sam, "create_workbook", title="Sam plan")
    assert not err
    item_id = text.split("(id ")[1].split(")")[0]
    assert "Sam plan" in call(sam, "list_workbooks")[0]
    assert "Sam plan" not in call(kim, "list_workbooks")[0]
    text, err = call(kim, "read_sheet", workbook=item_id)
    assert err and "No workbook" in text
    hub.put(f"/api/shares/{item_id}", headers=sam, json={"username": "kim", "role": "viewer"})
    assert "Sam plan" in call(kim, "list_workbooks")[0]
    assert not call(kim, "read_sheet", workbook=item_id)[1]
    text, err = call(kim, "delete_workbook", workbook=item_id)
    assert err and "only view" in text
    assert "Sam plan" in call({}, "list_workbooks")[0]


def test_new_menu_and_search_as_the_person(hub):
    now = int(time.time())

    def person(name):
        t = sign_token(SECRET, {"kind": "access", "name": name, "role": "member", "aud": "sheets",
                                "iat": now, "exp": now + 300})  # fmt: skip
        return {"Authorization": f"Bearer {t}"}

    sam, kim = person("sam"), person("kim")
    assert hub.get("/api/create", headers=sam).json() == {"kinds": ["sheet"]}
    r = hub.post("/api/create/sheet", headers=sam, json={"title": "Quarterly zeppelin plan"})
    assert r.status_code == 201, r.text
    made = r.json()
    assert made["open"] == f"/w/{made['id']}" and made["title"] == "Quarterly zeppelin plan"
    assert hub.get(f"/api/workbooks/{made['id']}", headers=sam).status_code == 200
    got = hub.get("/api/search?q=zeppelin", headers=sam).json()
    assert [(i["id"], i["kind"], i["open"]) for i in got["items"]] == [
        (made["id"], "sheet", made["open"])
    ]
    assert hub.get("/api/search?q=zeppelin", headers=kim).json()["items"] == []
    assert hub.post("/api/create/page", headers=sam, json={}).status_code == 404


def test_search_finds_words_inside_cells(client):
    wb = client.post("/api/workbooks", headers=AUTH, json={"title": "Budget"}).json()
    sid = wb["data"]["sheets"][0]["id"]
    client.patch(f"/api/workbooks/{wb['id']}", headers=AUTH,
                 json={"ops": [{"op": "set", "sheet": sid,
                                "cells": {"B7": "Dirigible hangar rent"}}]})  # fmt: skip
    got = client.get("/api/search?q=dirigible", headers=AUTH).json()["items"]
    assert [i["id"] for i in got] == [wb["id"]]
    assert "Dirigible hangar rent" in got[0]["snippet"]
