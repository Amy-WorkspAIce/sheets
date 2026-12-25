# Sheets

Spreadsheets for [Amy-WorkspAIce](https://github.com/Amy-WorkspAIce): a grid like Excel or Google
Sheets that **Amy can work in**. Ask in chat ("make a budget for the offsite", "total my expenses
by month", "what's the average deal size in the Q3 pipeline?") and Amy finds, reads, fills in and
calculates with your workbooks. Every change, yours or Amy's, is kept in the workbook's history.

## Features (v0.2)

- **Grid**: type values or formulas, select ranges with mouse or Shift+arrows, copy and paste
  (to and from Excel or Google Sheets; formulas pasted here shift their references like in any
  spreadsheet, `$` pins them), undo/redo, bold/italic, alignment, fill and text colors,
  borders (all, outside, thick outside, inside, one edge, double bottom), number formats
  (number, whole, percent, currency, date, text, or any Excel pattern such as `#,##0.0 "kg"`,
  `0.0%`, `d mmm yyyy`, `h:mm AM/PM` or `#,##0;(#,##0)`), column widths, several sheets per
  workbook. Selection sum, average and count at the bottom.
- **Validation**: limit what a range takes: a dropdown list (typed items, or the values in a
  range, even on another sheet), numbers, whole numbers, dates or a text length, compared with
  more/less than, at least/most, (not) equal, (not) between. Other input is refused (from the
  grid and from Amy) or, if you choose, allowed and marked with a red corner.
- **Formulas**, computed on the server so Amy and exports always see what you see: arithmetic,
  comparisons, `&`, ranges (`A1:B9`), other sheets (`Data!A1`, `'My data'!A1`) and
  `SUM AVERAGE MEDIAN MIN MAX COUNT COUNTA COUNTBLANK PRODUCT ROUND ROUNDUP ROUNDDOWN INT MOD ABS
  SQRT POWER IF IFERROR AND OR NOT ISBLANK ISNUMBER ISTEXT ISERROR SUMIF COUNTIF AVERAGEIF VLOOKUP
  HLOOKUP XLOOKUP INDEX MATCH CONCAT TEXTJOIN LEN LEFT RIGHT MID UPPER LOWER PROPER TRIM TODAY NOW
  DATE YEAR MONTH DAY`. Errors show as `#DIV/0!`, `#REF!`, `#NAME?`... with a hint on hover.
  After an edit only the cells that depend on it are computed again (`app/calc.py`), and the
  grid gets back only what changed, so big workbooks stay quick.
- **Rows and columns**: insert and delete them (right-click a cell or a header); every
  formula that points past them follows, on every sheet, and references to deleted cells become
  `#REF!`, as in Excel.
- **Sort and filter**: sort by a column (A→Z, Z→A); filter a range with a dropdown on each
  header (pick values, "contains", or a condition like > 100). Filters only hide rows in the
  grid; the data stays as it is.
- **Freeze panes** (top rows, left columns), **merged cells**, and **conditional formatting**
  (greater, less, at least, at most, (not) equal, (not) between, text contains, empty, not
  empty, color scale).
- **Charts** from a range: columns, bars, stacked, line, area, pie, scatter. They float over
  the grid (drag to move, drag the corner to resize) and redraw when the data changes.
- **AI in the grid** (with the AI Platform connected): ask about the data or the selection,
  have a formula explained, or fill a column from an instruction ("the country of the city in
  column B"); you see the values before they're written. Pick the model in Settings.
- **Live**: when Amy changes a workbook you have open, it updates in place. Edits are small
  operations on the latest version, so you and Amy can work at once.
- **History**: every version, who made it; restore any of them.
- **Import and export Excel** (.xlsx) with everything above both ways, as Excel's own:
  values and formulas, styles, colors, borders, number formats, widths, merges, frozen panes,
  the filter's range, conditional formats (in the same order of precedence), validation and
  charts (checked in Microsoft Excel). An import says what it left out (data bars, icon sets,
  formula rules...). CSV/TSV import, and a sheet as CSV.
- **Sort the list** by last changed, name or who changed it last, either way, like Home's
  Files page (`GET /api/workbooks?sort=&dir=`; `list_workbooks` takes them too). **Live**:
  every tab of a browser shares one stream of changes, so many open tabs don't wait.
- **Amy's tools (MCP)** at `/mcp`: `list_workbooks`, `read_sheet` (a grid of computed values
  with column letters and row numbers, plus the formulas), `create_workbook`, `write_cells`
  (a block of rows), `set_cells`, `clear_range`, `format_cells`, `add_sheet`, `rename_sheet`,
  `delete_sheet`, `rename_workbook`, `calculate` (work out a formula without writing it),
  `insert_rows`, `delete_rows`, `insert_columns`, `delete_columns`, `sort_range`, `set_filter`,
  `clear_filter`, `freeze_panes`, `merge_cells`, `add_conditional_format`,
  `clear_conditional_formats`, `add_validation`, `clear_validation`, `add_chart`, `list_charts`,
  `delete_chart` and `delete_workbook`
  (asks first).

## Undo for everything, live cursors and phones (v0.12)

- **Undo covers every edit** (AMY-32): inserting and deleting rows or columns, sorting, merging,
  sheets (add, rename, move, delete), freeze, filters, rules, validation, charts and column
  widths, not only typing and formatting. Before, any of the first few cleared Undo. The server
  works out how to undo each edit (`undo: true` on an edit returns the operations), so undoing
  puts back exactly what changed and keeps other people's edits elsewhere. If someone else
  inserts, deletes or sorts while you work, your Undo starts again from there, and the grid says so.
- **Live cursors** (AMY-36): everyone with the workbook open sees each other's selection as a
  colored outline with the person's name ("typing" while they edit). The people here are listed
  next to Share; click one to jump to where they are.
- **Merged cells stay put** (AMY-31): a merged area no longer disappears when its top row scrolls
  out of view (or is hidden by a filter).
- **Phones** (AMY-86): tap a cell to select it and tap it again to edit (in the formula bar,
  which stays above the keyboard and doesn't zoom the page); drag the round handle at the
  selection's corner to select a range; a long press on a cell, row or column opens its menu
  (insert, delete, sort, merge, freeze), and so does the ⋯ button in the formula bar. The toolbar
  is one row you can swipe.

## Sharing, phones and customizing (v0.6)

- **Your own workbooks:** a new workbook belongs to whoever made it. **Share** (next to Export)
  adds people as viewer (look only) or editor (change, trash), or everyone signed in, and can
  give the workbook to someone else. Only the owner shares it or deletes it for good.
  Workbooks from before accounts belong to the first admin who signs in and stay shared with
  everyone as editor. Lists, search, live changes and Home's files only show what you can see.
  The app's key and hub service accounts still see everything (AMY-54).
- **Dragging works on phones:** charts move and resize with a finger after a short hold (AMY-84).
- **Admins can turn parts off** in the Admin Dashboard (Apps → Customize): charts and AI help (AMY-87).

## Bots work for someone (v0.9)

What a hub service account makes (a workbook, by the API or an Amy tool) is shared with the person
who made or approved the account in the hub, as editor, and the response says who
(`shared_with`). Without one, the install's owner sees it, as before (AMY-183).

A service account may only do what its scopes list. A grant from an Admin Dashboard too old to send scopes may do nothing:
every request gets a 403 asking to update the Admin Dashboard (AMY-129).

## Signing in and Home (v0.5)

- **Sign in with your account:** Open in the Admin Dashboard (or Home) now signs you in as
  yourself (`#amy-id=`), and the app's key no longer goes to the browser. Everyone signed in
  sees what they own or what was shared with them (v0.6).
- **Files for Home:** `GET/PATCH/DELETE /api/files` lists workbooks for the Home app, which calls it
  with a 5-minute access token from the hub.

## Service accounts (v0.4)

The hub's **service accounts** (bots, agents, scripts) can be given this app with chosen
**scopes** (files:read, files:write, ai:use; listed in `amy-app.json` and `GET /api/scopes`). The hub sends the
account's name, a hash of its key and its scopes; the key then works here with only those
(a refusal names the missing scope). Backups, exports, settings and service accounts stay with
the main key. `GET /api/service-accounts/me` says what a key may do.

## Install

From the **hub**: install the AI Platform first, then Sheets. The hub connects Sheets to the AI
Platform (it appears under *Settings → Connected apps* there), and **Open** signs you in.

Standalone:

```bash
docker run -d --name amy-sheets -p 8510:8510 -v amy-sheets-data:/data ghcr.io/amy-workspaice/sheets
docker logs amy-sheets   # prints the generated API key once
```

Then connect it in the AI Platform: *Settings → Connected apps → Add*, URL
`http://<host>:8510/mcp`, and Sheets' API key.

| Variable | Default | |
|---|---|---|
| `AMY_API_KEY` | generated into `/data/secrets/api_key` | Key for the web UI, API and MCP. |
| `AMY_DATA_DIR` | `/data` | SQLite database and secrets. |
| `AMY_TRASH_DAYS` | `30` | Days deleted workbooks are kept. |
| `AMY_AI_URL`, `AMY_AI_KEY` | | The AI Platform, for AI inside the grid (optional). |

## API

All under `/api`, with `Authorization: Bearer <key>`:

| Method | Path | |
|---|---|---|
| GET/POST | `/api/workbooks` | List (`?q=` searches, `?trash=true`) or create (`{title}`). |
| GET | `/api/workbooks/{id}` | The workbook (`data`: sheets with typed cells, styles, widths) and every cell's computed `values`. |
| PATCH | `/api/workbooks/{id}` | `{ops: [...], title?}`: `set`, `style`, `width`, `grow`, `add_sheet`, `rename_sheet`, `delete_sheet`, `move_sheet`, `insert_rows`, `delete_rows`, `insert_cols`, `delete_cols`, `sort`, `set_filter`, `clear_filter`, `freeze`, `merge`, `unmerge`, `add_cf`, `delete_cf`, `clear_cf`, `add_validation`, `delete_validation`, `clear_validation`, `add_chart`, `update_chart`, `delete_chart`, `set_sheet` (a sheet's settings), `restore_sheet` (put a deleted sheet back) (see `app/book.py`). Returns the workbook with values; with `delta: true`, only what changed (see `applyDelta` in `frontend/src/api.ts`); with `undo: true`, also `undo`: the operations that take it back. |
| DELETE | `/api/workbooks/{id}` | Move to trash (`?forever=true` from the trash). |
| POST | `/api/workbooks/{id}/restore` | Take it out of the trash. |
| GET | `/api/workbooks/{id}/revisions[/{rev}]` | History; one version with its values. |
| POST | `/api/workbooks/{id}/revisions/{rev}/restore` | Restore a version (as a new one). |
| GET | `/api/workbooks/{id}/export?format=xlsx\|csv[&sheet=]` | Download. |
| POST | `/api/import` | Multipart `file`: .xlsx, .csv, .tsv, .txt. |
| GET | `/charts/{workbook}/{chart}/{sig}.png` | A chart's picture, drawn from the current data. No key: the address is signed (the workbook view gives each chart its `src`). ETag until the data changes. |
| GET/PUT | `/api/settings` | `{ai_model}`: the model the grid's AI uses (null: the first available). |
| GET | `/api/ai/models` | Chat models on the AI Platform. |
| POST | `/api/ai/ask`, `/api/ai/explain`, `/api/ai/fill` | `{workbook, sheet?, range?, cell?, question?, instruction?}`: an answer, a formula explained, or `{cells}` suggested for a one-column range (not written). |
| GET/POST | `/api/workbooks/{id}/presence` | Who else has it open and their selection; an open grid posts `{client, sheet, range, editing}` (at least every 45 s) or `{client, gone: true}`. |
| GET | `/api/events[?workbook=id]` | Server-sent events: `{type, workbook, version, by, client, reshaped}`; for one workbook also `presence` events. |
| POST | `/mcp` | MCP (Streamable HTTP, JSON responses). |

## Develop

```bash
cd backend && pip install -e ".[dev]" && ruff check . && ruff format --check . && pytest
AMY_DATA_DIR=./data AMY_API_KEY=dev AMY_STATIC_DIR=../frontend/dist uvicorn app.main:create_app --factory --port 8510
cd frontend && npm ci && npm run dev   # proxies /api and /mcp to :8510
```

Design notes: [docs/design.md](docs/design.md). Decision: strategy ADR-0011.

## License

[AGPL-3.0-or-later](LICENSE). You may self-host, modify, and redistribute it. If you
offer a modified version to users over a network, you must publish your changes.
