"""Hub service accounts with scopes (AMY-116)."""

import hashlib
import json
from pathlib import Path

from app.scopes import SCOPES
from tests.conftest import AUTH


def test_every_route_has_a_scope(client):
    assert SCOPES.uncovered(client.app) == []
    manifest = json.loads((Path(__file__).parents[2] / "amy-app.json").read_text("utf-8"))
    assert manifest["scopes"] == SCOPES.manifest()
    assert manifest["service_accounts"] == "/api/service-accounts/hub"


def test_hub_service_account_gets_only_its_scopes(client):
    key = "amy_" + "q" * 40
    body = {"name": "Reader", "key_hash": hashlib.sha256(key.encode()).hexdigest(),
            "grants": {"scopes": ["files:read", "fly:write"]}}  # fmt: skip
    bot = {"Authorization": f"Bearer {key}"}
    assert client.get("/api/workbooks", headers=bot).status_code == 401
    r = client.put("/api/service-accounts/hub/r1", json=body, headers=AUTH)
    assert r.json()["notes"] == ["Sheets has no scope fly:write"]
    assert client.get("/api/workbooks", headers=bot).status_code == 200
    r = client.post("/api/workbooks", json={"name": "Budget"}, headers=bot)
    assert r.status_code == 403 and "files:write" in r.json()["detail"]
    assert client.get("/api/backup", headers=bot).status_code in (401, 403)
    assert client.put("/api/service-accounts/hub/r2", json=body, headers=bot).status_code == 403
    assert client.get("/api/service-accounts/me", headers=bot).json()["scopes"] == ["files:read"]

    def rpc(method, params):
        msg = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        return client.post("/mcp", json=msg, headers=bot).json()["result"]

    names = {t["name"] for t in rpc("tools/list", {})["tools"]}
    assert names and all(n.startswith(("list_", "read_", "calculate")) for n in names)
    assert SCOPES.uncovered_tools(client.app.state.mcp.tools) == []

    assert client.delete("/api/service-accounts/hub/r1", headers=AUTH).status_code == 204
    assert client.get("/api/workbooks", headers=bot).status_code == 401


def test_amy_129_a_grant_without_scopes_may_do_nothing(client):
    key = "amy_" + "o" * 40
    body = {"name": "Old", "key_hash": hashlib.sha256(key.encode()).hexdigest(), "grants": {}}
    r = client.put("/api/service-accounts/hub/o1", json=body, headers=AUTH)
    assert any("update the Admin Dashboard" in n for n in r.json()["notes"])
    r = client.get("/api/workbooks", headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 403 and "AMY-129" in r.json()["detail"]
