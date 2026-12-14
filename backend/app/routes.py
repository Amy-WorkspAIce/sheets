"""Sheets' web API (``/api``), live change events, and the MCP endpoint (``/mcp``)."""

import asyncio
import hmac
import json
import re
from typing import Literal

from amy_common.ai import AIError
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from app import __version__, assist, book, files, sheetcharts
from app.book import BookError
from app.security import require_api_key
from app.service import ALL, Workbooks

public = APIRouter()
router = APIRouter(prefix="/api", dependencies=[Depends(require_api_key)])
mcp = APIRouter(dependencies=[Depends(require_api_key)])

MAX_UPLOAD = 30_000_000


def _books(request: Request) -> Workbooks:
    return request.app.state.books


@public.get("/health")
async def health() -> dict:
    return {"status": "ok", "version": __version__}


@router.get("/system")
async def system(request: Request) -> dict:
    s = request.app.state.settings
    return {"version": __version__, "ai": bool(s.ai_url and s.ai_key), "trash_days": s.trash_days}


# ---- workbooks ----


class NewWorkbook(BaseModel):
    title: str = Field(default="Untitled", max_length=300)


class Edit(BaseModel):
    # Operations (see app.book.apply): set, style, width, grow, add/rename/delete/move_sheet,
    # insert/delete_rows, insert/delete_cols, sort, set/clear_filter, freeze, merge, unmerge,
    # add/delete/clear_cf, add/update/delete_chart. Applied to the latest version; no conflicts.
    ops: list[dict] = Field(default_factory=list, max_length=5000)
    title: str | None = Field(default=None, max_length=300)
    # The tab that sent it, so its own change events can be told apart.
    client: str | None = Field(default=None, max_length=64)


@router.get("/workbooks")
async def list_workbooks(
    request: Request, q: str = Query("", max_length=200), trash: bool = False
) -> list[dict]:
    db = _books(request).db
    if q.strip() and not trash:
        return db.search(q, limit=200)
    return db.list_workbooks(trash=trash)


@router.post("/workbooks", status_code=201)
async def create_workbook(request: Request, body: NewWorkbook) -> dict:
    return _books(request).view(_books(request).create(body.title))


def _get(request: Request, wb_id: str) -> dict:
    wb = _books(request).db.get(wb_id)
    if wb is None:
        raise HTTPException(404, "No such workbook")
    return wb


@router.get("/workbooks/{wb_id}")
async def get_workbook(request: Request, wb_id: str) -> dict:
    return _books(request).view(_get(request, wb_id))


@router.patch("/workbooks/{wb_id}")
async def edit_workbook(request: Request, wb_id: str, body: Edit) -> dict:
    try:
        wb = _books(request).edit(wb_id, body.ops, title=body.title, client=body.client)
    except KeyError:
        raise HTTPException(404, "No such workbook") from None
    except BookError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _books(request).view(wb)


@router.delete("/workbooks/{wb_id}", status_code=204)
async def delete_workbook(request: Request, wb_id: str, forever: bool = False) -> Response:
    books = _books(request)
    done = books.db.purge(wb_id) if forever else books.trash(wb_id)
    if not done:
        raise HTTPException(404, "No such workbook" + (" in the trash" if forever else ""))
    return Response(status_code=204)


@router.post("/workbooks/{wb_id}/restore")
async def restore_workbook(request: Request, wb_id: str) -> dict:
    if not _books(request).untrash(wb_id):
        raise HTTPException(404, "No such workbook in the trash")
    return _books(request).view(_get(request, wb_id))


# ---- revisions ----


@router.get("/workbooks/{wb_id}/revisions")
async def list_revisions(request: Request, wb_id: str) -> list[dict]:
    _get(request, wb_id)
    return _books(request).db.revisions(wb_id)


@router.get("/workbooks/{wb_id}/revisions/{rev_id}")
async def get_revision(request: Request, wb_id: str, rev_id: str) -> dict:
    rev = _books(request).db.revision(wb_id, rev_id)
    if rev is None:
        raise HTTPException(404, "No such revision")
    from app import book

    return {**rev, "values": book.values(rev["data"])}


@router.post("/workbooks/{wb_id}/revisions/{rev_id}/restore")
async def restore_revision(request: Request, wb_id: str, rev_id: str) -> dict:
    books = _books(request)
    rev = books.db.revision(wb_id, rev_id)
    if rev is None:
        raise HTTPException(404, "No such revision")
    wb = books.replace(
        wb_id, rev["data"], rev["title"], "you", f"Restored version {rev['version']}"
    )
    return _books(request).view(wb)


# ---- import / export ----


@router.get("/workbooks/{wb_id}/export")
async def export_workbook(
    request: Request,
    wb_id: str,
    format: Literal["xlsx", "csv"] = "xlsx",
    sheet: str | None = None,
) -> Response:
    wb = _get(request, wb_id)
    name = re.sub(r"[^\w\- ]+", "", wb["title"]).strip()[:80] or "workbook"
    if format == "csv":
        try:
            body = files.export_csv(wb["data"], sheet).encode()
        except BookError as exc:
            raise HTTPException(400, str(exc)) from exc
        media = "text/csv; charset=utf-8"
    else:
        body = files.export_xlsx(wb["data"])
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(
        body, media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{name}.{format}"'},
    )  # fmt: skip


@router.post("/import", status_code=201)
async def import_workbook(request: Request, file: UploadFile = File(...)) -> dict:  # noqa: B008
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "That file is too big (30 MB at most).")
    try:
        title, content = files.import_file(file.filename or "Imported", data)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    wb = _books(request).create(title, content, author="import", note=f"Imported {file.filename}")
    return _books(request).view(wb)


# ---- charts ----


@public.get("/charts/{wb_id}/{chart_id}/{sig}.png")
async def chart_png(request: Request, wb_id: str, chart_id: str, sig: str) -> Response:
    """A chart's picture, drawn from the current data. No key: images can't send one, so the
    address is signed instead (see app.sheetcharts)."""
    good = sheetcharts.signature(request.app.state.api_key, wb_id, chart_id)
    if not hmac.compare_digest(good, sig):
        raise HTTPException(404, "No such chart")
    wb = _books(request).db.get(wb_id)
    if wb is None:
        raise HTTPException(404, "No such chart")
    data = book.ensure(wb["data"])
    vals = book.values(data)
    for sheet in data["sheets"]:
        spec = next((c for c in sheet["charts"] if c["id"] == chart_id), None)
        if spec:
            tag = sheetcharts.etag(spec, vals[sheet["id"]])
            headers = {"ETag": f'"{tag}"', "Cache-Control": "private, no-cache",
                       "X-Content-Type-Options": "nosniff"}  # fmt: skip
            if request.headers.get("if-none-match") == f'"{tag}"':
                return Response(status_code=304, headers=headers)
            png = await asyncio.to_thread(sheetcharts.png, spec, vals[sheet["id"]], tag)
            return Response(png, media_type="image/png", headers=headers)
    raise HTTPException(404, "No such chart")


# ---- settings and AI ----


class SettingsPatch(BaseModel):
    ai_model: str | None = Field(default=None, max_length=200)


@router.get("/settings")
async def get_settings(request: Request) -> dict:
    return {
        "ai_model": _books(request).db.setting("ai_model"),
        "ai": request.app.state.ai.configured,
    }


@router.put("/settings")
async def put_settings(request: Request, body: SettingsPatch) -> dict:
    _books(request).db.set_setting("ai_model", body.ai_model or None)
    return await get_settings(request)


def _ai_error(exc: AIError) -> HTTPException:
    return HTTPException(503 if "No AI Platform" in str(exc) else 502, str(exc))


@router.get("/ai/models")
async def ai_models(request: Request) -> list[dict]:
    try:
        return [{"id": m.id} for m in await request.app.state.ai.chat_models()]
    except AIError as exc:
        raise _ai_error(exc) from exc


class AiRequest(BaseModel):
    workbook: str
    sheet: str | None = None
    range: str | None = Field(default=None, max_length=40)
    cell: str | None = Field(default=None, max_length=12)
    question: str | None = Field(default=None, max_length=4000)
    instruction: str | None = Field(default=None, max_length=4000)


def _ai_target(request: Request, body: AiRequest) -> tuple[dict, dict]:
    wb = _get(request, body.workbook)
    book.ensure(wb["data"])
    try:
        return wb, book.find_sheet(wb["data"], body.sheet)
    except BookError as exc:
        raise HTTPException(400, str(exc)) from exc


async def _run_ai(coro) -> dict:
    try:
        return await coro
    except AIError as exc:
        raise _ai_error(exc) from exc


@router.post("/ai/ask")
async def ai_ask(request: Request, body: AiRequest) -> dict:
    """Answer a question about the sheet (and the selection)."""
    if not (body.question or "").strip():
        raise HTTPException(400, "Ask a question.")
    wb, sheet = _ai_target(request, body)
    ai, db = request.app.state.ai, _books(request).db
    answer = await _run_ai(assist.ask(ai, db, wb, sheet, body.range, body.question.strip()))
    return {"answer": answer}


@router.post("/ai/explain")
async def ai_explain(request: Request, body: AiRequest) -> dict:
    """Explain the formula in a cell."""
    wb, sheet = _ai_target(request, body)
    ai, db = request.app.state.ai, _books(request).db
    return {"answer": await _run_ai(assist.explain(ai, db, wb, sheet, body.cell or "A1"))}


@router.post("/ai/fill")
async def ai_fill(request: Request, body: AiRequest) -> dict:
    """Suggested values for a one-column range, from an instruction. Nothing is written: the
    grid shows them and writes them when the user accepts."""
    if not (body.instruction or "").strip() or not body.range:
        raise HTTPException(400, "Select cells in one column and say what to fill in.")
    wb, sheet = _ai_target(request, body)
    ai, db = request.app.state.ai, _books(request).db
    cells = await _run_ai(assist.fill(ai, db, wb, sheet, body.range, body.instruction.strip()))
    return {"cells": cells}


# ---- live changes ----


@router.get("/events")
async def events(request: Request, workbook: str | None = None) -> StreamingResponse:
    """Server-sent events: {"type": "created" | "changed" | "deleted", "workbook", "version",
    "by", "client"} for one workbook, or for all of them."""
    hub = _books(request).events
    channel = workbook or ALL

    async def stream():
        q = hub.subscribe(channel)
        try:
            yield "retry: 3000\n\n"
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(q.get(), 15)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            hub.unsubscribe(channel, q)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---- MCP ----


@mcp.post("/mcp")
async def mcp_post(request: Request) -> Response:
    return await request.app.state.mcp.handle(request)


@public.get("/mcp")
async def mcp_get() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})
