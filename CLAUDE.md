# Notes for AI coding assistants

**Sheets** is an Amy-WorkspAIce app: spreadsheets that Amy can read and edit (ADR-0011 in the
strategy repo). Read `docs/design.md` first.

- Same stack as the other suite apps: Python/FastAPI backend, React/Vite/TS frontend (our own
  grid), SQLite in `/data`, one container, port 8510.
- Formulas are computed on the server only (`app/formulas.py`, our own engine); the browser
  shows the values each API answer carries. Keep the engine's display rules and
  `frontend/src/grid.ts` `display()` in step.
- Edits are operations applied to the latest version (`app/book.py`); there's no base_version
  and no conflict UI. Shape changes (insert/delete rows and columns, sort) and their formula
  rewriting live in `app/structure.py`; keep the browser's filter and conditional-format rules
  (`frontend/src/views/GridExtras.tsx`) in step with it.
- Charts reuse the Docs renderer (`app/charts.py`, keep it in step with Docs).
- Amy reaches Sheets through MCP at `/mcp` (`app/mcp.py` is a small server of our own, not the
  SDK; `app/tools.py` holds the tools). The hub registers it with the AI Platform because
  `amy-app.json` has `"mcp": "/mcp"`. Keep tool results short and errors written as advice to
  the model.
- Any AI inside the grid goes through the AI Platform's API at `AMY_AI_URL` with `AMY_AI_KEY`
  (optional). Never load models here.
- Brand: follow https://github.com/Amy-WorkspAIce/brand (tokens, fonts and logos are vendored
  in `frontend/src/brand` and `frontend/public/brand`). Name: `Amy-WorkspAIce`.
- Checks: `ruff check . && ruff format --check . && pytest` in `backend/`; `npm run build` in
  `frontend/`.
- License is AGPL-3.0-or-later (public repo); only add dependencies with compatible licenses.
