"""Application entrypoint: ``uvicorn app.main:create_app --factory``."""

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

import httpx
from amy_common.ai import AIClient
from amy_common.backup import apply_pending_restore, backup_router
from amy_common.files import files_router
from amy_common.hub_accounts import HubAccounts
from amy_common.mcp import McpServer
from amy_common.people import People
from amy_common.sharing import Sharing
from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import __version__, export, routes, search_api, tools, trash_api
from app.config import Settings, get_settings
from app.db import Database
from app.file_api import SheetsFiles
from app.scopes import SCOPES
from app.security import load_or_create_api_key, require_api_key
from app.service import Events, Presence, Workbooks

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, http: httpx.AsyncClient | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        sweeper = asyncio.create_task(_empty_trash_daily(app))
        yield
        sweeper.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sweeper
        await app.state.http.aclose()

    apply_pending_restore(settings.data_dir)
    app = FastAPI(title="Sheets", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.api_key = load_or_create_api_key(settings)
    app.state.hub_accounts = HubAccounts(
        settings.data_dir / "service-accounts.db", "Sheets", SCOPES
    )
    app.state.people = People(settings.data_dir / "accounts.db", settings.hub_secret, "sheets",
                              "Sheets", "shs_")  # fmt: skip
    app.state.http = http or httpx.AsyncClient(timeout=30)
    app.state.books = Workbooks(Database(settings.data_dir / "sheets.db"), Events())
    app.state.presence = Presence(app.state.books.events)
    app.state.sharing = Sharing(app.state.people, "workbook", "workbook", param="wb_id")
    app.state.sharing.accounts = app.state.hub_accounts
    app.state.sharing.adopt(app.state.books.db.all_ids())
    app.state.books.key = app.state.api_key
    app.state.ai = AIClient(settings.ai_url, settings.ai_key, app.state.http, app="Sheets")
    app.state.mcp = McpServer(
        "Sheets",
        __version__,
        tools.INSTRUCTIONS,
        tools.tools(app.state.books, app.state.sharing),
        scopes=SCOPES,
    )

    app.add_middleware(GZipMiddleware, minimum_size=2048)
    exporter = export.exporter(app.state.books)
    app.include_router(backup_router(settings.data_dir, "sheets", __version__, exporter=exporter))
    app.include_router(routes.public)
    app.include_router(app.state.people.router(databases=[settings.data_dir / "sheets.db"]))
    app.include_router(trash_api.router)
    app.include_router(routes.router)
    app.include_router(app.state.sharing.router(require_api_key))
    files = SheetsFiles(app.state.books, app.state.sharing)
    app.include_router(files_router(files, require_api_key))
    app.include_router(search_api.search(files, require_api_key))
    app.include_router(app.state.hub_accounts.router(require_api_key))
    app.include_router(routes.mcp)
    _mount_frontend(app, settings)
    return app


async def _empty_trash_daily(app: FastAPI) -> None:
    while True:
        try:
            gone = app.state.books.db.purge_older_than(app.state.settings.trash_days * 86400)
            if gone:
                log.info("Emptied %d workbook(s) from the trash", gone)
        except Exception:  # noqa: BLE001
            log.exception("Emptying the trash failed")
        await asyncio.sleep(86400)


def _mount_frontend(app: FastAPI, settings: Settings) -> None:
    """Serve the built React app, falling back to index.html for client-side routes."""
    static = settings.static_dir
    index = static / "index.html"
    if not index.exists():
        return

    if (static / "assets").is_dir():
        app.mount("/assets", ImmutableStaticFiles(directory=static / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        if path.split("/", 1)[0] in ("api", "mcp"):
            raise HTTPException(404, "Not found")
        candidate = (static / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(static.resolve()):
            return FileResponse(candidate, headers=NO_CACHE)
        return FileResponse(index, headers=NO_CACHE)


NO_CACHE = {"Cache-Control": "no-cache"}


class ImmutableStaticFiles(StaticFiles):
    """Vite bundles have content hashes in their names, so they can be cached forever."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response
