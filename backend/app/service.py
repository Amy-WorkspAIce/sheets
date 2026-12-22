"""Workbook operations shared by the web API and Amy's tools: storage plus change events."""

import asyncio
import time
from collections import defaultdict

from app import book, calc, sheetcharts
from app.db import Database

ALL = "*"


class Events:
    """Change notices for open grids and workbook lists (server-sent events)."""

    def __init__(self):
        self.queues: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def publish(self, wb_id: str, event: dict, everyone: bool = True) -> None:
        for channel in (wb_id, ALL) if everyone else (wb_id,):
            for q in list(self.queues.get(channel, ())):
                if not q.full():
                    q.put_nowait({"workbook": wb_id, **event})

    def subscribe(self, channel: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self.queues[channel].add(q)
        return q

    def unsubscribe(self, channel: str, q: asyncio.Queue) -> None:
        self.queues[channel].discard(q)
        if not self.queues[channel]:
            self.queues.pop(channel, None)


class Presence:
    """Who has a workbook open and where their selection is, so editors can show each other's
    cursors. Kept in memory only; an entry goes away when its tab says so or stops checking in."""

    TTL = 45

    def __init__(self, events: Events):
        self.events = events
        self.open: dict[str, dict[str, dict]] = defaultdict(dict)

    def _fresh(self, wb_id: str) -> dict[str, dict]:
        now = time.monotonic()
        here = self.open.get(wb_id, {})
        for client in [c for c, p in here.items() if now - p["seen"] > self.TTL]:
            here.pop(client)
            self.events.publish(wb_id, {"type": "presence", "client": client, "gone": True}, False)
        if not here:
            self.open.pop(wb_id, None)
        return here

    def update(self, wb_id: str, client: str, name: str, spot: dict | None) -> None:
        """``spot`` is {"sheet", "range", "editing"}; None when the tab closes."""
        here = self._fresh(wb_id)
        if spot is None:
            if here.pop(client, None) is not None:
                self.events.publish(wb_id, {"type": "presence", "client": client, "gone": True},
                                    False)  # fmt: skip
            return
        entry = {"client": client, "name": name, **spot}
        old = here.get(client)
        self.open[wb_id][client] = {**entry, "seen": time.monotonic()}
        if old is None or any(old.get(k) != v for k, v in entry.items()):
            self.events.publish(wb_id, {"type": "presence", **entry}, False)

    def here(self, wb_id: str) -> list[dict]:
        return [{k: v for k, v in p.items() if k != "seen"} for p in self._fresh(wb_id).values()]


class Workbooks:
    def __init__(self, db: Database, events: Events):
        self.db = db
        self.events = events

    def _changed(
        self, wb: dict, kind: str = "changed", client: str | None = None, reshaped: bool = False
    ) -> None:
        self.events.publish(
            wb["id"],
            {
                "type": kind,
                "version": wb.get("version"),
                "by": wb.get("updated_by", "you"),
                "client": client,
                "reshaped": reshaped,
            },  # fmt: skip
        )

    key: str = ""

    def view(self, wb: dict) -> dict:
        """What the grid gets: the workbook with every cell's computed value, and where each
        chart's picture is."""
        out = {k: v for k, v in wb.items() if k != "text"}
        out["data"] = book.ensure(out["data"])
        out["values"] = calc.values(wb)
        self._sign(out)
        return out

    def _sign(self, out: dict) -> None:
        for s in out["data"]["sheets"]:
            for ch in s["charts"]:
                ch["src"] = sheetcharts.src(self.key, out["id"], ch["id"])

    def delta(self, wb: dict, before: dict, changed: dict | None) -> dict:
        """What an editor that has ``before`` needs to reach ``wb``: sheets whose cells or
        styles changed send just those, others whole; values send only what changed (all of
        them when the workbook was computed in full)."""
        out = {k: v for k, v in wb.items() if k not in ("text", "data")}
        old = {s["id"]: s for s in book.ensure(before["data"])["sheets"]}
        sheets = []
        for s in wb["data"]["sheets"]:
            prev = old.get(s["id"])
            if prev is None or any(
                prev.get(k) != s.get(k) for k in s if k not in ("cells", "styles")
            ):
                sheets.append({"id": s["id"], "whole": s})
                continue
            patch: dict = {"id": s["id"]}
            for part in ("cells", "styles"):
                a, b = prev[part], s[part]
                diff = {k: v for k, v in b.items() if a.get(k) != v}
                diff.update({k: None for k in a if k not in b})
                if diff:
                    patch[part] = diff
            sheets.append(patch)
        out["delta"] = {"base": before["version"], "order": [s["id"] for s in wb["data"]["sheets"]],
                        "sheets": sheets}  # fmt: skip
        if changed is None:
            out["values"] = calc.values(wb)
        else:
            out["delta"]["values"] = changed
        signed = {"id": wb["id"], "data": {"sheets": [p["whole"] for p in sheets if "whole" in p]}}
        self._sign(signed)
        return out

    def create(self, title: str, data: dict | None = None, author: str = "you",
               note: str = "") -> dict:  # fmt: skip
        data = book.normalize(data) if data else book.new_book()
        wb = self.db.create(title.strip()[:300] or "Untitled", data, book.text(data), author, note)
        self._changed(wb, "created")
        return wb

    def edit(self, wb_id: str, ops: list[dict], **kw) -> dict:
        """Apply operations to the latest version. KeyError if missing, BookError if an
        operation doesn't fit."""
        return self.edit_steps(wb_id, ops, **kw)[0]

    def edit_steps(
        self,
        wb_id: str,
        ops: list[dict],
        *,
        title: str | None = None,
        author: str = "you",
        note: str = "",
        new_revision: bool = False,
        client: str | None = None,
    ) -> tuple[dict, dict, dict | None]:
        """(new version, the version it was made from, the values that changed or None when
        everything was computed again)."""
        seen: dict = {}

        def change(wb: dict):
            seen["before"] = dict(wb)
            data = book.apply(wb["data"], ops)
            return (
                (title.strip()[:300] or wb["title"]) if title else wb["title"],
                data,
                book.text(data),
            )

        wb = self.db.update(wb_id, change, author, note, new_revision)
        changed = calc.advance(wb_id, seen["before"]["version"], wb)
        self._changed(wb, client=client, reshaped=book.reshapes(ops))
        return wb, seen["before"], changed

    def replace(self, wb_id: str, data: dict, title: str, author: str, note: str) -> dict:
        """Swap in whole workbook data (restores)."""
        data = book.normalize(data)
        wb = self.db.update(wb_id, lambda _wb: (title, data, book.text(data)), author, note, True)
        self._changed(wb, reshaped=True)
        return wb

    def trash(self, wb_id: str) -> bool:
        ok = self.db.trash(wb_id)
        if ok:
            self.events.publish(wb_id, {"type": "deleted", "by": "you"})
        return ok

    def untrash(self, wb_id: str) -> bool:
        ok = self.db.untrash(wb_id)
        if ok:
            self.events.publish(wb_id, {"type": "created", "by": "you"})
        return ok

    def find(self, ref: str) -> dict | None:
        """A workbook by id, else by title (exact, then the most recent containing it)."""
        ref = (ref or "").strip()
        if not ref:
            return None
        wb = self.db.get(ref)
        if wb:
            return wb
        found = self.db.search(ref, limit=50)
        exact = [w for w in found if w["title"].lower() == ref.lower()]
        pick = (
            exact[0]
            if exact
            else next((w for w in found if ref.lower() in w["title"].lower()), None)
        )
        return self.db.get(pick["id"]) if pick else None
