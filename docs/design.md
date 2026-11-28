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

## Later

- Insert and delete rows/columns (with reference rewriting), sorting and filters, freeze panes.
- Charts from a range (the Docs chart renderer), conditional formatting, merged cells.
- AI inside the grid through the AI Platform ("fill this column", "explain this formula").
