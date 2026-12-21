"""What a hub service account makes is shared with the person it works for (AMY-183)."""

import hashlib
import time

from amy_common.identity import sign_token

from tests.conftest import AUTH
from tests.test_people_files import SECRET, hub  # noqa: F401


def person(c, name, role="member"):
    t = sign_token(SECRET, {"name": name, "role": role, "aud": "sheets", "jti": name,
                            "exp": time.time() + 60})  # fmt: skip
    return {
        "Authorization": f"Bearer {c.post('/api/auth/hub', json={'token': t}).json()['session']}"
    }


def test_what_a_bot_makes_is_shared_with_its_sponsor_amy_183(hub):  # noqa: F811
    person(hub, "alex", "admin")
    sam, kim = person(hub, "sam"), person(hub, "kim")
    key = "amy_" + "s" * 40
    body = {"name": "storybook", "key_hash": hashlib.sha256(key.encode()).hexdigest(),
            "grants": {"scopes": ["files:read", "files:write"]}, "sponsor": "sam"}  # fmt: skip
    assert hub.put("/api/service-accounts/hub/s1", json=body, headers=AUTH).status_code == 200
    bot = {"Authorization": f"Bearer {key}"}
    made = hub.post("/api/workbooks", headers=bot, json={"title": "Plan"})
    assert made.status_code in (200, 201), made.text
    assert made.json()["shared_with"] == "sam"
    assert hub.get(f"/api/workbooks/{made.json()['id']}", headers=sam).json()["role"] == "editor"
    assert hub.get(f"/api/workbooks/{made.json()['id']}", headers=kim).status_code == 404
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "create_workbook", "arguments": {"title": "By tool"}}}  # fmt: skip
    text = hub.post("/mcp", json=call, headers=bot).json()["result"]["content"][0]["text"]
    assert "Shared with sam." in text
    assert "By tool" in [x["title"] for x in hub.get("/api/workbooks", headers=sam).json()]
