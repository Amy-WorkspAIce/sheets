"""Workbook operations shared by the web API and Amy's tools: storage plus change events."""

import asyncio
from collections import defaultdict

from app import book, sheetcharts
from app.db import Database

ALL = "*"  # the channel for "some workbook was created, changed or deleted"


class Events:
    """Change notices for open grids and workbook lists (server-sent events)."""

    def __init__(self):
        self.queues: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def publish(self, wb_id: str, event: dict) -> None:
        for channel in (wb_id, ALL):
            for q in list(self.queues.get(channel, ())):
                if not q.full():  # a stalled listener misses events rather than stall us
                    q.put_nowait({"workbook": wb_id, **event})

    def subscribe(self, channel: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self.queues[channel].add(q)
        return q

    def unsubscribe(self, channel: str, q: asyncio.Queue) -> None:
        self.queues[channel].discard(q)
        if not self.queues[channel]:
            self.queues.pop(channel, None)


class Workbooks:
    def __init__(self, db: Database, events: Events):
        self.db = db
        self.events = events

    def _changed(self, wb: dict, kind: str = "changed", client: str | None = None) -> None:
        self.events.publish(
            wb["id"],
            {
                "type": kind,
                "version": wb.get("version"),
                "by": wb.get("updated_by", "you"),
                "client": client,
            },  # fmt: skip
        )

    # The app's key, to sign chart picture addresses (set at startup).
    key: str = ""

    def view(self, wb: dict) -> dict:
        """What the grid gets: the workbook with every cell's computed value, and where each
        chart's picture is."""
        out = {k: v for k, v in wb.items() if k != "text"}
        out["data"] = book.ensure(out["data"])
        out["values"] = book.values(out["data"])
        for s in out["data"]["sheets"]:
            for ch in s["charts"]:
                ch["src"] = sheetcharts.src(self.key, wb["id"], ch["id"])
        return out

    def create(self, title: str, data: dict | None = None, author: str = "you",
               note: str = "") -> dict:  # fmt: skip
        data = book.normalize(data) if data else book.new_book()
        wb = self.db.create(title.strip()[:300] or "Untitled", data, book.text(data), author, note)
        self._changed(wb, "created")
        return wb

    def edit(
        self,
        wb_id: str,
        ops: list[dict],
        *,
        title: str | None = None,
        author: str = "you",
        note: str = "",
        new_revision: bool = False,
        client: str | None = None,
    ) -> dict:
        """Apply operations to the latest version. KeyError if missing, BookError if an
        operation doesn't fit."""

        def change(wb: dict):
            data = book.apply(wb["data"], ops)
            return (
                (title.strip()[:300] or wb["title"]) if title else wb["title"],
                data,
                book.text(data),
            )

        wb = self.db.update(wb_id, change, author, note, new_revision)
        self._changed(wb, client=client)
        return wb

    def replace(self, wb_id: str, data: dict, title: str, author: str, note: str) -> dict:
        """Swap in whole workbook data (restores)."""
        data = book.normalize(data)
        wb = self.db.update(wb_id, lambda _wb: (title, data, book.text(data)), author, note, True)
        self._changed(wb)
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
