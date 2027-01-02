# Sheets: design

## Storage (app/db.py, app/book.py)

One SQLite database (`/data/sheets.db`): `workbooks` (title, the workbook as JSON, its text for
search, a version, who changed it last, `deleted_at` for the trash) and `revisions` (full
snapshots; the user's edits coalesce for 10 minutes, Amy's always start a new one; 200 kept).

A workbook is `{"sheets": [{id, name, rows, cols, cells, styles, widths}]}`. `cells` maps an
address to **what was typed** (`"=SUM(B2:B9)"`, `"12%"`, `"Tea"`); values are never stored.
Typing `12%`, `$5` or `2026-01-31` also sets the matching number format.

## Edits are operations

The grid and Amy both change a workbook with small operations (`set` cells, `style`, `width`,
`grow`, `add_sheet`, `rename_sheet`, `delete_sheet`, `move_sheet`), applied inside one SQLite
transaction to the latest version. So there are no edit conflicts: two people (or a person and
Amy) changing different cells both land; the same cell ends with whoever wrote last, and the
other value is in History. Renaming a sheet rewrites formulas that point at it.

The grid shows its own changes at once, sends them in order, and takes the computed values
from each answer. Change events carry the sending tab's id, so a tab ignores its own and
reloads on anyone else's (waiting until it isn't mid-edit).

## Formulas (app/formulas.py)

A small engine of our own: a tokenizer, a Pratt parser (Excel precedence: comparisons < `&` <
`+ -` < `* /` < `^`, with unary minus binding tightest, so `-2^2` is 4) and an evaluator with
memoization and cycle detection (`#CIRC!`). Errors are values and spread like in other
spreadsheets; `IF` only evaluates the branch it takes; `IFERROR` and `ISERROR` see errors
instead of passing them on. Ranges skip text and blanks in aggregates. Dates are serial numbers
from 1899-12-30, like Excel's, so they survive the round trip to .xlsx.

Every save recomputes the whole workbook. That's simple and fast enough for the sizes a
self-hosted suite sees (the cap is 200,000 filled cells); incremental recalculation can come if
it's ever needed.

Why not a library: the Python options are either heavy (`formulas` pulls in numpy, scipy and
more) or unmaintained (`pycel`), and the browser engines (Univer, HyperFormula) would mean
computing in the browser, where Amy can't see the results. One engine on the server keeps what
Amy reads and what the user sees the same.

## How Amy reads and writes

`read_sheet` returns a Markdown table with column letters and row numbers (so Amy can address
cells), the values as displayed (number formats applied), then the formulas, cut at 2,500 cells
with advice on the next range to read. Write tools report the computed values of the formulas
they wrote and point out errors, so Amy can check its work without reading again. `calculate`
answers a one-off formula against the workbook without writing it.

## Changing a sheet's shape (app/structure.py)

Inserting or deleting rows or columns moves cells, styles and widths, and rewrites **every
formula on every sheet** that refers to the changed sheet: a reference at or past the insert
point moves (relative and `$absolute` alike, as in Excel), a range spanning it grows, a range
losing some of its rows shrinks, and a reference (or range) losing all of them becomes
`#REF!`. References are found with one regex over the formula text outside string literals,
so the rest of the formula stays exactly as typed.

Merged areas, conditional-format ranges, charts (range and anchor) and the filter move with
their cells, and go when their cells are deleted. Sorting moves whole rows of the range
(cells and styles); formulas in moved rows shift like a cut and paste, so `=B5*2` sorted to row
2 reads `=B2*2`. These changes can't be undone cell by cell in the grid (the undo stack is
cleared); History has the version before.

## Sheet extras

Each sheet also keeps `merges`, `freeze`, `filter`, `cf` (conditional formats) and `charts`.
Filters hide rows in the grid only: they're a view, so Amy's `read_sheet` still shows every row
(and says a filter is active). Conditional formats are evaluated in the browser from the
computed values, and exported to Excel as Excel rules. Workbooks saved before v0.2 get the
empty extras when they're read (`book.ensure`).

## Charts (app/sheetcharts.py)

A chart is a spec on the sheet (type, range, title, anchor cell, size, series in columns or
rows, header). The picture is drawn with the same matplotlib renderer as Docs (a validated
colorblind-safe palette) on request at `/charts/<workbook>/<chart>/<sig>.png`. Images can't
send the API key, so the address carries an HMAC of the ids under the app's key instead; the
picture is drawn from the current data, with an ETag of that data so the browser keeps its
copy until something changes, and a small in-memory cache. Nothing is written to disk.

## AI in the grid (app/assist.py)

Through the AI Platform's OpenAI-compatible API (the suite's shared client, `amy_common.ai`;
the suite's chat model unless one is picked in Settings). Ask
and explain send the sheet (and selection) as a Markdown table with column letters and row
numbers, formulas shown next to their values. Fill sends each target row's other columns as
JSON (named by the header row) and asks for a JSON array with one value per row; the grid
shows the values and writes them only when the user accepts.

There is no `=AI()` formula on purpose: formulas recalculate on every change, and a model
answers differently (and slowly) each time, so the sheet would never settle. Filling writes
plain values instead; fill again to refresh them.

## Later

- Incremental recalculation for very large workbooks.
- Data validation (dropdown lists), number formats with custom patterns, cell borders.
- Real-time co-editing cursors once the suite has more than one user per app.
