"""The share box suggests people, and a password reset ends sessions already open
(AMY-159, AMY-199)."""

import time
import uuid

from amy_common.identity import sign_token

from tests.test_people_files import SECRET, hub  # noqa: F401


def signed(**claims) -> dict:
    body = {"aud": "sheets", "jti": uuid.uuid4().hex, "exp": time.time() + 60, **claims}
    return {"token": sign_token(SECRET, body)}


def person(c, name: str) -> dict:
    session = c.post("/api/auth/hub", json=signed(name=name, role="member")).json()["session"]
    return {"Authorization": f"Bearer {session}"}


def test_the_share_box_suggests_people(hub):  # noqa: F811
    sam = person(hub, "sam")
    person(hub, "sally")
    person(hub, "kim")
    r = hub.get("/api/people/suggest?q=s", headers=sam)
    assert r.status_code == 200
    assert [p["username"] for p in r.json()["people"]] == ["sally", "sam"]
    assert hub.get("/api/people/suggest?q=s").status_code == 401


def test_a_password_reset_ends_open_sessions(hub):  # noqa: F811
    sam = person(hub, "sam")
    reset = signed(kind="account-changed", name="sam", role="member", sign_out=True)
    assert hub.post("/api/auth/hub/account-changed", json=reset).status_code == 200
    assert hub.get("/api/people/suggest?q=s", headers=sam).status_code == 401
