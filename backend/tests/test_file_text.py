"""The files API gives an item's content as text (amy-common 0.9, for Brain)."""

from tests.conftest import AUTH


def test_file_text(client):
    r = client.post("/api/workbooks", headers=AUTH, json={"title": "Plan"})
    sheet = r.json()["data"]["sheets"][0]["name"]
    client.patch(
        f"/api/workbooks/{r.json()['id']}",
        headers=AUTH,
        json={"ops": [{"op": "set", "sheet": sheet, "cells": {"A1": "Rent"}}]},
    )
    item_id = r.json()["id"]
    got = client.get(f"/api/files/{item_id}/text", headers=AUTH).json()
    assert got["id"] == item_id and got["name"] == "Plan" and "Rent" in got["text"]
    assert client.get("/api/files/nope/text", headers=AUTH).status_code == 404
