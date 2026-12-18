"""The shared files API for Home (ADR-0017). Sheets has no folders yet."""

from amy_common.files import FileError, matches
from amy_common.identity import AccessError, current


class SheetsFiles:
    app = "Sheets"

    def __init__(self, service, sharing=None):
        self.s = service
        self.sharing = sharing

    @staticmethod
    def by() -> str:
        a = current()
        return "you" if a.service else a.username

    def _need(self, item_id: str, need: str) -> None:
        if self.sharing is None:
            return
        a = current()
        try:
            self.sharing.require(item_id, None if a.service else a, need)
        except AccessError as exc:
            raise FileError(str(exc), exc.status) from exc

    @staticmethod
    def _item(r: dict) -> dict:
        return {"id": r["id"], "name": r["title"] or "Untitled", "kind": "sheet",
                "folder": None, "path": "", "updated_at": r.get("updated_at"),
                "updated_by": r.get("updated_by"), "open": f"/w/{r['id']}"}  # fmt: skip

    def _get(self, item_id: str, need: str = "editor") -> dict:
        self._need(item_id, need)
        r = self.s.db.get(item_id)
        if r is None:
            raise FileError("No such workbook.", 404)
        return r

    def items(self, folder: str | None, q: str, recent: bool, limit: int) -> list[dict]:
        if folder:
            return []
        if q:
            rows = self.s.db.search(q, limit=limit)
            rows = [r for r in rows if matches(q, r.get("title"), r.get("preview"), r.get("text"))]
        else:
            rows = self.s.db.list_workbooks(limit=500)
        a = current()
        seen = self.sharing.visible(None if a.service else a) if self.sharing else None
        return [self._item(r) for r in rows if seen is None or r["id"] in seen][:limit]

    def folders(self) -> list[dict]:
        return []

    def rename(self, item_id: str, name: str) -> dict:
        self._get(item_id)
        return self._item(self.s.edit(item_id, [], title=name, author=self.by()))

    def move(self, item_id: str, folder: str | None) -> dict:
        if folder:
            raise FileError("Sheets has no folders yet.")
        return self._item(self._get(item_id))

    def text(self, item_id: str) -> dict:
        r = self._get(item_id, "viewer")
        return self._item(r) | {"text": r.get("text") or ""}

    def delete(self, item_id: str) -> None:
        self._get(item_id)
        self.s.trash(item_id)
