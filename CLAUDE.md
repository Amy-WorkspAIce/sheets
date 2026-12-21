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
- Charts are drawn by `amy_common.charts` (the same renderer as Docs and Slides).
- Amy reaches Sheets through MCP at `/mcp` (`amy_common.mcp`, a small server of our own, not the
  SDK; `app/tools.py` holds the tools). The hub registers it with the AI Platform because
  `amy-app.json` has `"mcp": "/mcp"`. Keep tool results short and errors written as advice to
  the model.
- Any AI inside the grid goes through the AI Platform's API at `AMY_AI_URL` with `AMY_AI_KEY`
  (optional). Never load models here.
- Shared code comes from `amy-common` (https://github.com/Amy-WorkspAIce/common), pinned to a
  release tag in `backend/pyproject.toml`: `ai`, `mcp`, `charts`. Fix bugs there, not with a local
  copy; while working on both, `pip install -e ../common` into this venv.
- Brand: follow https://github.com/Amy-WorkspAIce/brand (tokens, fonts and logos are vendored
  in `frontend/src/brand` and `frontend/public/brand`). Name: `Amy-WorkspAIce`.
- Checks: `ruff check . && ruff format --check . && pytest` in `backend/`; `npm run build` in
  `frontend/`.
- License is AGPL-3.0-or-later (public repo); only add dependencies with compatible licenses.
- **No comments in code** (ADR-0018). Explain with clear names, and Python docstrings or JSDoc
  on declarations. A workaround, to-do or known limit goes on a card in the AMY backlog, never
  in a comment. Linter directives (`# noqa`, `# type: ignore`, `// @ts-expect-error`) are fine.
  CI enforces it: `python scripts/no_comments.py` (Python, YAML, TOML, shell, Dockerfiles) and
  `node ../scripts/no-comments.mjs` from `frontend/` (TS, JS, CSS, HTML).
- Scripts print UTF-8 (AMY-186): every Python script's entry point calls `utf8_output()` first, which reconfigures stdout and stderr to UTF-8 with `errors="replace"` (copy it from `scripts/no_comments.py`), so non-ASCII text can't crash on a Windows console or a pipe. Node scripts already write UTF-8.
