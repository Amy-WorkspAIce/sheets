"""Sheets' web API (``/api``), live change events, and the MCP endpoint (``/mcp``)."""

import asyncio
import hmac
import json
import re
from typing import Literal

from amy_common.ai import AIError
from amy_common.create import CreateIn, created
from amy_common.files import FileError, sort_rows
from amy_common.identity import AccessError
from amy_common.sharing import actor_of
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from app import __version__, assist, book, calc, files, sheetcharts
from app.book import BookError
from app.security import require_api_key
from app.service import ALL, Workbooks

public = APIRouter()


def _sharing_guard(request: Request) -> None:
    """Workbooks in the path: viewer to read, editor to change (amy_common.sharing)."""
    request.app.state.sharing.guard()(request)


router = APIRouter(prefix="/api", dependencies=[Depends(require_api_key), Depends(_sharing_guard)])
mcp = APIRouter(dependencies=[Depends(require_api_key)])

MAX_UPLOAD = 30_000_000


def _books(request: Request) -> Workbooks:
    return request.app.state.books


def _by(request: Request) -> str:
    """Who a change is credited to: the person signed in, or "you" for the app's key."""
    a = actor_of(request)
    return a.username if a else "you"


def _visible(request: Request, rows: list[dict]) -> list[dict]:
    seen = request.app.state.sharing.visible(actor_of(request))
    if seen is None:
        return rows
    return [{**r, "role": seen[r["id"]]} for r in rows if r["id"] in seen]


def _need(request: Request, wb_id: str, need: str) -> str:
    try:
        return request.app.state.sharing.require(wb_id, actor_of(request), need)
    except AccessError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@public.get("/health")
async def health() -> dict:
    return {"status": "ok", "version": __version__}


@router.get("/system")
async def system(request: Request) -> dict:
    s = request.app.state.settings
    me = actor_of(request)
    return {"version": __version__, "ai": bool(s.ai_url and s.ai_key), "trash_days": s.trash_days,
            "accounts": bool(s.hub_secret), "me": me.username if me else None}  # fmt: skip


class NewWorkbook(BaseModel):
    title: str = Field(default="Untitled", max_length=300)


class Edit(BaseModel):
    ops: list[dict] = Field(default_factory=list, max_length=5000)
    title: str | None = Field(default=None, max_length=300)
    client: str | None = Field(default=None, max_length=64)
    delta: bool = False
    undo: bool = False


@router.get("/workbooks")
async def list_workbooks(
    request: Request,
    q: str = Query("", max_length=200),
    trash: bool = False,
    sort: str | None = None,
    dir: str | None = None,
) -> list[dict]:
    """Workbooks, newest first, or in the files API's order with ``sort`` and ``dir``
    (updated, name, updated_by; asc or desc), the same as Home's Files page (AMY-212)."""
    db = _books(request).db
    if q.strip() and not trash:
        rows = _visible(request, db.search(q, limit=200))
    else:
        rows = _visible(request, db.list_workbooks(trash=trash, limit=2000 if sort else 500))
    try:
        return sort_rows(rows, sort, dir)
    except FileError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/workbooks", status_code=201)
async def create_workbook(request: Request, body: NewWorkbook) -> dict:
    wb = _books(request).create(body.title, author=_by(request))
    shared = request.app.state.sharing.claim_request(wb["id"], request)
    return _books(request).view(wb) | ({"shared_with": shared} if shared else {})


@router.get("/create")
async def create_kinds() -> dict:
    """What Home's New menu can make here (AMY-267, ``amy_common.create``)."""
    return {"kinds": ["sheet"]}


@router.post("/create/{kind}", status_code=201)
async def create_from_home(request: Request, kind: str, body: CreateIn) -> dict:
    """A new workbook made from Home's New menu, with where it opens."""
    if kind != "sheet":
        raise HTTPException(404, f"Sheets can't make a {kind} from Home.")
    wb = _books(request).create(body.title, author=_by(request))
    request.app.state.sharing.claim_request(wb["id"], request)
    return created({"id": wb["id"], "title": wb["title"], "open": f"/w/{wb['id']}"})


def _get(request: Request, wb_id: str) -> dict:
    wb = _books(request).db.get(wb_id)
    if wb is None:
        raise HTTPException(404, "No such workbook")
    return wb


@router.get("/workbooks/{wb_id}")
async def get_workbook(request: Request, wb_id: str) -> dict:
    view = _books(request).view(_get(request, wb_id))
    return {**view, "role": _need(request, wb_id, "viewer")}


@router.patch("/workbooks/{wb_id}")
async def edit_workbook(request: Request, wb_id: str, body: Edit) -> dict:
    try:
        wb, before, changed = _books(request).edit_steps(
            wb_id, body.ops, title=body.title, client=body.client, author=_by(request)
        )
    except KeyError:
        raise HTTPException(404, "No such workbook") from None
    except BookError as exc:
        raise HTTPException(400, str(exc)) from exc
    books = _books(request)
    out = books.delta(wb, before, changed) if body.delta else books.view(wb)
    if body.undo:
        out["undo"] = book.undo_ops(before["data"], wb["data"], body.ops)
    return out


class Spot(BaseModel):
    client: str = Field(min_length=1, max_length=64)
    sheet: str | None = Field(default=None, max_length=16)
    range: str | None = Field(default=None, max_length=40)
    editing: bool = False
    gone: bool = False


@router.get("/workbooks/{wb_id}/presence")
async def presence(request: Request, wb_id: str) -> list[dict]:
    """Who else has the workbook open, and which cells they have selected."""
    _get(request, wb_id)
    _need(request, wb_id, "viewer")
    return request.app.state.presence.here(wb_id)


@router.post("/workbooks/{wb_id}/presence", status_code=204)
async def say_where(request: Request, wb_id: str, body: Spot) -> Response:
    """An open grid says where its selection is (at least every 45 seconds while open), or that
    it closed; others get it as a "presence" event."""
    _get(request, wb_id)
    _need(request, wb_id, "viewer")
    spot = (
        None if body.gone else {"sheet": body.sheet, "range": body.range, "editing": body.editing}
    )
    request.app.state.presence.update(wb_id, body.client, _by(request), spot)
    return Response(status_code=204)


@router.delete("/workbooks/{wb_id}", status_code=204)
async def delete_workbook(request: Request, wb_id: str, forever: bool = False) -> Response:
    books = _books(request)
    if forever:
        _need(request, wb_id, "owner")
    done = books.db.purge(wb_id) if forever else books.trash(wb_id)
    if not done:
        raise HTTPException(404, "No such workbook" + (" in the trash" if forever else ""))
    if forever:
        request.app.state.sharing.forget(wb_id)
    return Response(status_code=204)


@router.post("/workbooks/{wb_id}/restore")
async def restore_workbook(request: Request, wb_id: str) -> dict:
    if not _books(request).untrash(wb_id):
        raise HTTPException(404, "No such workbook in the trash")
    return _books(request).view(_get(request, wb_id))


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
    notes: list[str] = []
    try:
        title, content = files.import_file(file.filename or "Imported", data, notes)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    wb = _books(request).create(
        title, content, author=_by(request), note=f"Imported {file.filename}"
    )
    shared = request.app.state.sharing.claim_request(wb["id"], request)
    extra = {"shared_with": shared} if shared else {}
    return _books(request).view(wb) | extra | {"left_out": notes}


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
    vals = calc.values(wb)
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


class SettingsPatch(BaseModel):
    ai_model: str | None = Field(default=None, max_length=200)


@router.get("/settings")
async def get_settings(request: Request) -> dict:
    """``suite_default``: the suite's chat model (AMY-269), used unless one is picked here."""
    chosen = _books(request).db.setting("ai_model")
    ai = request.app.state.ai
    suite = (await ai.choices("chat", chosen or None))["suite_default"] if ai.configured else None
    return {"ai_model": chosen, "ai": ai.configured, "suite_default": suite}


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
    _need(request, body.workbook, "viewer")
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


@router.get("/events")
async def events(request: Request, workbook: str | None = None) -> StreamingResponse:
    """Server-sent events: {"type": "created" | "changed" | "deleted", "workbook", "version",
    "by", "client", "reshaped"} and {"type": "presence", "client", "name", "sheet", "range",
    "editing" | "gone"}, for one workbook or for every workbook the person can see. The browser
    opens the all-workbooks stream once and shares it between tabs (AMY-213)."""
    hub = _books(request).events
    channel = workbook or ALL
    if workbook:
        _need(request, workbook, "viewer")
    sharing = request.app.state.sharing
    actor = actor_of(request)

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
                if channel == ALL and actor and not sharing.role(event.get("workbook", ""), actor):
                    continue
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            hub.unsubscribe(channel, q)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@mcp.post("/mcp")
async def mcp_post(request: Request) -> Response:
    return await request.app.state.mcp.handle(request)


@public.get("/mcp")
async def mcp_get() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})
