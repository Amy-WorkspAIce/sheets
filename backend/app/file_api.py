"""The shared files API for Home (ADR-0017). Sheets has no folders yet."""

from amy_common.files import FileError, matches


class SheetsFiles:
    app = "Sheets"

    def __init__(self, service):
        self.s = service

    @staticmethod
    def by() -> str:
        return "you"

    @staticmethod
    def _item(r: dict) -> dict:
        return {"id": r["id"], "name": r["title"] or "Untitled", "kind": "sheet",
                "folder": None, "path": "", "updated_at": r.get("updated_at"),
                "updated_by": r.get("updated_by"), "open": f"/w/{r['id']}"}  # fmt: skip

    def _get(self, item_id: str) -> dict:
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
            rows = self.s.db.list_workbooks(limit=limit)
        return [self._item(r) for r in rows]

    def folders(self) -> list[dict]:
        return []

    def rename(self, item_id: str, name: str) -> dict:
        self._get(item_id)
        return self._item(self.s.edit(item_id, [], title=name, author=self.by()))

    def move(self, item_id: str, folder: str | None) -> dict:
        if folder:
            raise FileError("Sheets has no folders yet.")
        return self._item(self._get(item_id))

    def delete(self, item_id: str) -> None:
        self._get(item_id)
        self.s.trash(item_id)
