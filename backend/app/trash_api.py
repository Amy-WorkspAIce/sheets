"""Sheets's part of Home's Trash (AMY-275, ``amy_common.trash``): the workbooks you deleted, with
Restore and Delete forever going through Sheets's own routes, so the same checks apply.
Sheets empties its trash after ``trash_days`` (30, the same as every app)."""

from amy_common.trash import ITEM_ID, trash_item
from fastapi import APIRouter, Depends, HTTPException, Request

from app import routes
from app.security import require_api_key

router = APIRouter(prefix="/api/suite/trash", dependencies=[Depends(require_api_key)])


def _check(item_id: str) -> None:
    if not ITEM_ID.match(item_id):
        raise HTTPException(404, "Not in the trash.")


@router.get("")
async def trash(request: Request) -> dict:
    """What you deleted here, newest first."""
    days = request.app.state.settings.trash_days
    rows = await routes.list_workbooks(request, q="", trash=True, sort=None, dir=None)
    items = [trash_item({"id": r["id"], "title": r.get("title"), "kind": "workbook",
                         "deleted_at": r.get("deleted_at"), "deleted_by": r.get("updated_by"),
                         "open": f"/w/{r['id']}"}, days) for r in rows]  # fmt: skip
    items.sort(key=lambda i: -i["deleted_at"])
    return {"app": "sheets", "keep_days": days, "items": items}


@router.post("/{item_id}/restore")
async def restore(request: Request, item_id: str) -> dict:
    """Put it back where it was."""
    _check(item_id)
    await routes.restore_workbook(request, item_id)
    return {"restored": True, "open": f"/w/{item_id}"}


@router.delete("/{item_id}")
async def forget(request: Request, item_id: str) -> dict:
    """Delete it for good, before the trash period ends."""
    _check(item_id)
    await routes.delete_workbook(request, item_id, forever=True)
    return {"deleted": True}
