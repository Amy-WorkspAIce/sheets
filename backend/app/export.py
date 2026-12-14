"""Sheets' export in open formats (AMY-63): what ``GET /api/export`` returns:
workbooks as Excel files and every table as JSON. Trashed items are only in database/."""

from amy_common.backup import safe_name, sqlite_export

from app import files as files_mod


def exporter(service):
    def files():
        for w in service.db.list_workbooks(limit=1_000_000):
            wb = service.db.get(w["id"])
            if wb is None:
                continue
            yield (
                f"workbooks/{safe_name(wb['title'], 'workbook')}.xlsx",
                files_mod.export_xlsx(wb["data"]),
            )
        yield from sqlite_export(service.db.path)

    return files
