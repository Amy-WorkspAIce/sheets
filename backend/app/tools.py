"""Amy's tools for Sheets (served over MCP at /mcp).

Amy reads sheets as grids of computed values (with the formulas listed), and writes blocks
of rows or single cells; formulas start with "=" and are computed here, so what Amy reads back
is what the user sees. Every change is a revision by "amy"; only deleting a workbook asks first.
"""

import time

from app import book
from app.book import BookError
from app.formulas import Err, Workbook, addr, col_name, parse_ref
from app.mcp import McpTool, ToolFailed
from app.service import Workbooks

INSTRUCTIONS = (
    "The user's spreadsheets (workbooks with sheets of cells, like Excel or Google Sheets). Find "
    "them with list_workbooks and read a sheet with read_sheet: you get the computed values as "
    "a grid with column letters and row numbers, plus the formulas. Write with write_cells (a "
    "block of rows from a start cell) or set_cells (scattered cells). Text starting with = is a "
    "formula (SUM, AVERAGE, IF, VLOOKUP, XLOOKUP, SUMIF, COUNTIF, ROUND, TODAY... and A1:B9 "
    "ranges, Sheet2!A1 references); prefer formulas over typing computed numbers, so the sheet "
    "stays live. Every change is saved as a revision the user can undo."
)

READ_CELLS = 2500
WB = {"type": "string", "description": "The workbook's id or exact title"}
SHEET = {"type": "string", "description": "Sheet name (optional; the first sheet if left out)"}
ROWS = {
    "type": "array",
    "description": 'Rows of cells, e.g. [["Item", "Price"], ["Tea", 4.5], ["Total", "=SUM(B2:B2)"]]. '
    "null skips a cell; an empty string clears it.",
    "items": {"type": "array", "items": {}},
}


def _ago(ts: float) -> str:
    s = max(0, time.time() - ts)
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    return f"{int(s // 86400)} days ago"


def _who(by: str) -> str:
    return "Amy" if by == "amy" else "the user" if by == "you" else by


def _cell_text(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def tools(books: Workbooks) -> list[McpTool]:
    def get(args: dict) -> dict:
        ref = str(args.get("workbook") or "")
        wb = books.find(ref)
        if wb is None:
            recent = ", ".join(f'"{w["title"]}"' for w in books.db.list_workbooks(limit=8))
            raise ToolFailed(
                f'No workbook "{ref}". Use list_workbooks to find it'
                + (f" (recent: {recent})." if recent else "; there are no workbooks yet.")
            )
        return wb

    def sheet_of(wb: dict, args: dict) -> dict:
        try:
            return book.find_sheet(wb["data"], args.get("sheet"))
        except BookError as exc:
            raise ToolFailed(str(exc)) from exc

    def edit(wb: dict, ops: list[dict], note: str, title: str | None = None) -> dict:
        try:
            return books.edit(wb["id"], ops, title=title, author="amy", note=note,
                              new_revision=True)  # fmt: skip
        except BookError as exc:
            raise ToolFailed(str(exc)) from exc

    def results(saved: dict, sheet_id: str, cells: dict) -> str:
        """The computed values of the formulas just written, and any errors."""
        sheet = next(s for s in saved["data"]["sheets"] if s["id"] == sheet_id)
        vals = book.values(saved["data"])[sheet_id]
        formulas = [a for a, v in cells.items() if v and str(v).startswith("=")]
        errors = [a for a in cells if isinstance(vals.get(a), Err)]
        out = []
        if formulas:
            shown = [
                f"{a} = {book.shown(vals.get(a), sheet['styles'].get(a))}" for a in formulas[:20]
            ]
            out.append("Results: " + "; ".join(shown) + (" …" if len(formulas) > 20 else ""))
        if errors:
            out.append(
                "Errors in " + ", ".join(errors[:10]) + ": check those formulas (#NAME? is an "
                "unknown function or a typo, #REF! a missing sheet, #VALUE! text where a number "
                "was needed, #CIRC! a formula that refers to itself)."
            )
        return (" " + " ".join(out)) if out else ""

    async def list_workbooks(args: dict) -> str:
        query = str(args.get("query") or "").strip()
        found = books.db.search(query, limit=25) if query else books.db.list_workbooks(limit=25)
        if not found:
            return "No workbooks match." if query else "There are no workbooks yet."
        return "\n".join(
            f'- "{w["title"]}" (id {w["id"]}), updated {_ago(w["updated_at"])} by '
            f"{_who(w['updated_by'])}"
            for w in found
        )

    async def read_sheet(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        try:
            rng = book.range_of(sheet, str(args.get("range") or "").strip() or None)
        except BookError as exc:
            raise ToolFailed(str(exc)) from exc
        tabs = []
        for s in wb["data"]["sheets"]:
            used = book.used_range(s)
            size = f"{addr(used[0], used[1])}:{addr(used[2], used[3])}" if used else "empty"
            tabs.append(f'"{s["name"]}" ({size})')
        head = [
            f"Workbook: {wb['title']} (id {wb['id']}, version {wb['version']}, updated "
            f"{_ago(wb['updated_at'])} by {_who(wb['updated_by'])})",
            "Sheets: " + ", ".join(tabs),
            f'Sheet "{sheet["name"]}"',
        ]
        if rng is None:
            return "\n".join(head) + "\n\n(empty sheet)"
        top, left, bottom, right = rng
        cut = ""
        if (bottom - top + 1) * (right - left + 1) > READ_CELLS:
            width = right - left + 1
            bottom = top + max(1, READ_CELLS // width) - 1
            cut = (f"\n\n[…more rows below {bottom + 1}. Read further with range, e.g. "
                   f"{addr(bottom + 1, left)}:{addr(min(bottom + 200, rng[2]), right)}.]")  # fmt: skip
        vals = book.values(wb["data"])[sheet["id"]]
        cols = [col_name(c) for c in range(left, right + 1)]
        lines = ["| | " + " | ".join(cols) + " |", "|---" * (len(cols) + 1) + "|"]
        formulas = []
        for r in range(top, bottom + 1):
            row = []
            for c in range(left, right + 1):
                a = addr(r, c)
                raw = sheet["cells"].get(a)
                row.append(_cell_text(book.shown(vals.get(a), sheet["styles"].get(a))))
                if raw and raw.startswith("="):
                    formulas.append(f"{a}: {raw}")
            lines.append(f"| {r + 1} | " + " | ".join(row) + " |")
        body = "\n".join(lines)
        if formulas:
            body += "\n\nFormulas:\n" + "\n".join(formulas[:400])
            if len(formulas) > 400:
                body += f"\n…and {len(formulas) - 400} more"
        return "\n".join(head) + "\n\n" + body + cut

    async def create_workbook(args: dict) -> str:
        title = str(args.get("title") or "").strip() or "Untitled"
        specs = args.get("sheets") or [{"name": "Sheet1", "rows": []}]
        if not isinstance(specs, list):
            raise ToolFailed('Give sheets as a list: [{"name": "Budget", "rows": [[...], ...]}].')
        ops: list[dict] = []
        names = []
        for i, spec in enumerate(specs):
            name = str((spec or {}).get("name") or f"Sheet{i + 1}")
            names.append(name)
            rows = (spec or {}).get("rows") or []
            try:
                cells = book.block({}, "A1", rows)
            except BookError as exc:
                raise ToolFailed(str(exc)) from exc
            ops.append({"op": "set", "sheet": name, "cells": cells})
            if spec.get("bold_first_row", True) and rows and len(rows) > 1:
                first = {addr(0, c): {"b": True} for c in range(len(rows[0]))}
                ops.append({"op": "style", "sheet": name, "cells": first})
        try:
            data = book.apply(book.new_book(names), ops) if names else book.new_book()
        except BookError as exc:
            raise ToolFailed(str(exc)) from exc
        wb = books.create(title, data, "amy", "Created")
        return f'Created "{wb["title"]}" (id {wb["id"]}) with sheets: ' + ", ".join(
            f'"{n}"' for n in names
        )

    async def write_cells(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        start = str(args.get("start") or "A1")
        try:
            cells = book.block(wb["data"], start, args.get("rows") or [])
        except BookError as exc:
            raise ToolFailed(str(exc)) from exc
        if not cells:
            raise ToolFailed("There's nothing to write; give rows with values.")
        ops = [{"op": "set", "sheet": sheet["id"], "cells": cells}]
        if args.get("bold_first_row"):
            first_row = parse_ref(start)[0]
            ops.append({"op": "style", "sheet": sheet["id"],
                        "cells": {a: {"b": True} for a in cells if parse_ref(a)[0] == first_row}})  # fmt: skip
        saved = edit(wb, ops, f"Wrote {len(cells)} cells from {start.upper()}")
        last = max(cells, key=lambda a: parse_ref(a))
        return (f'Wrote {len(cells)} cells in "{sheet["name"]}" ({start.upper()} to {last}).'
                + results(saved, sheet["id"], cells))  # fmt: skip

    async def set_cells(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        raw = args.get("cells")
        if not isinstance(raw, dict) or not raw:
            raise ToolFailed('Give cells as an object: {"B2": 42, "C2": "=B2*2"}.')
        cells = {}
        for a, v in raw.items():
            p = parse_ref(str(a))
            if p is None:
                raise ToolFailed(f'"{a}" isn\'t a cell address (like B3).')
            if isinstance(v, bool):
                v = "TRUE" if v else "FALSE"
            elif isinstance(v, float) and v.is_integer():
                v = int(v)
            cells[addr(*p)] = "" if v is None else str(v)
        saved = edit(wb, [{"op": "set", "sheet": sheet["id"], "cells": cells}],
                     f"Set {len(cells)} cells")  # fmt: skip
        return f'Set {", ".join(list(cells)[:12])} in "{sheet["name"]}".' + results(
            saved, sheet["id"], cells
        )

    async def clear_range(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        try:
            top, left, bottom, right = book.range_of(sheet, str(args.get("range") or "")) or (
                0,
                0,
                -1,
                -1,
            )
        except BookError as exc:
            raise ToolFailed(str(exc)) from exc
        cells = {a: None for a in sheet["cells"]
                 if (p := parse_ref(a)) and top <= p[0] <= bottom and left <= p[1] <= right}  # fmt: skip
        if not cells:
            return "Those cells are already empty."
        styles = {a: None for a in cells} if args.get("formatting") else {}
        ops = [{"op": "set", "sheet": sheet["id"], "cells": cells}]
        if styles:
            ops.append({"op": "style", "sheet": sheet["id"], "cells": styles})
        edit(wb, ops, f"Cleared {args.get('range')}")
        return f'Cleared {len(cells)} cells in "{sheet["name"]}".'

    async def format_cells(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        rng_text = str(args.get("range") or "")
        try:
            rng = book.range_of(sheet, rng_text)
        except BookError as exc:
            raise ToolFailed(str(exc)) from exc
        if rng is None or not rng_text:
            raise ToolFailed("Say which cells, as a range like A1:D1.")
        top, left, bottom, right = rng
        if (bottom - top + 1) * (right - left + 1) > 50_000:
            raise ToolFailed("That range is too big to format at once; use a smaller one.")
        style: dict = {}
        for key, name in (("b", "bold"), ("i", "italic")):
            if name in args:
                style[key] = bool(args[name])
        if args.get("align"):
            if args["align"] not in book.ALIGNS:
                raise ToolFailed("align is left, center or right.")
            style["align"] = args["align"]
        if args.get("number_format"):
            if args["number_format"] not in book.FORMATS:
                raise ToolFailed("number_format is one of: " + ", ".join(book.FORMATS) + ".")
            style["nf"] = args["number_format"]
        ops: list[dict] = []
        if style:
            cells = {
                addr(r, c): style for r in range(top, bottom + 1) for c in range(left, right + 1)
            }
            ops.append({"op": "style", "sheet": sheet["id"], "cells": cells})
        if args.get("column_width"):
            for c in range(left, right + 1):
                ops.append({"op": "width", "sheet": sheet["id"], "col": col_name(c),
                            "px": int(args["column_width"])})  # fmt: skip
        if not ops:
            raise ToolFailed(
                "Say what to change: bold, italic, align, number_format or column_width."
            )
        edit(wb, ops, f"Formatted {rng_text.upper()}")
        return f'Formatted {rng_text.upper()} in "{sheet["name"]}".'

    async def add_sheet(args: dict) -> str:
        wb = get(args)
        name = str(args.get("name") or "").strip()
        ops: list[dict] = [{"op": "add_sheet", "name": name}]
        rows = args.get("rows") or []
        if rows:
            try:
                ops.append({"op": "set", "sheet": name, "cells": book.block({}, "A1", rows)})
            except BookError as exc:
                raise ToolFailed(str(exc)) from exc
        edit(wb, ops, f'Added sheet "{name}"')
        return f'Added sheet "{name}" to "{wb["title"]}".'

    async def rename_sheet(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        new = str(args.get("new_name") or "")
        edit(wb, [{"op": "rename_sheet", "sheet": sheet["id"], "name": new}],
             f'Renamed sheet "{sheet["name"]}" to "{new}"')  # fmt: skip
        return f'Renamed "{sheet["name"]}" to "{new}" (formulas pointing at it follow).'

    async def delete_sheet(args: dict) -> str:
        wb = get(args)
        if not args.get("sheet"):
            raise ToolFailed("Say which sheet to delete.")
        sheet = sheet_of(wb, args)
        edit(wb, [{"op": "delete_sheet", "sheet": sheet["id"]}], f'Deleted sheet "{sheet["name"]}"')
        return f'Deleted sheet "{sheet["name"]}" (it stays in the workbook\'s history).'

    async def rename_workbook(args: dict) -> str:
        wb = get(args)
        title = str(args.get("title") or "").strip()
        if not title:
            raise ToolFailed("Give the new title.")
        edit(wb, [], f'Renamed to "{title}"', title=title)
        return f'Renamed "{wb["title"]}" to "{title}".'

    async def calculate(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        formula = str(args.get("formula") or "").strip().lstrip("=")
        if not formula:
            raise ToolFailed('Give a formula, like "=AVERAGE(B2:B40)".')
        engine = Workbook({s["name"]: s["cells"] for s in wb["data"]["sheets"]})
        value = engine.evaluate(formula, sheet["name"])
        if hasattr(value, "rows"):  # a bare range: show its first cell
            value = value.rows[0][0] if value.rows and value.rows[0] else None
        shown = book.shown(value, None)
        if isinstance(value, Err):
            return f"={formula} gives the error {shown}."
        return f"={formula} = {shown}"

    async def delete_workbook(args: dict) -> str:
        wb = get(args)
        books.trash(wb["id"])
        return f'Moved "{wb["title"]}" to the trash (the user can restore it for 30 days).'

    rng = {"type": "string", "description": "Cells like A1:D20"}
    return [
        McpTool("list_workbooks", "Find workbooks",
                "List the user's spreadsheets, most recently changed first, or find them by "
                "words in their title or cells.", list_workbooks,
                {"query": {"type": "string", "description": "Words to look for (optional)"}},
                read_only=True),
        McpTool("read_sheet", "Read a sheet",
                "Read a sheet's computed values as a grid (column letters, row numbers) and its "
                "formulas. Reads the used area, or a range.", read_sheet,
                {"workbook": WB, "sheet": SHEET, "range": rng}, ["workbook"], read_only=True),
        McpTool("create_workbook", "Create a workbook",
                "Create a spreadsheet, optionally with sheets of rows (written from A1; the "
                "first row is bolded as a header).", create_workbook,
                {"title": {"type": "string"},
                 "sheets": {"type": "array", "items": {"type": "object", "properties": {
                     "name": {"type": "string"}, "rows": ROWS,
                     "bold_first_row": {"type": "boolean"}}}}},
                ["title"]),
        McpTool("write_cells", "Write cells",
                "Write a block of rows starting at a cell (A1 by default). Values or formulas "
                "(text starting with =). Returns the formulas' results.", write_cells,
                {"workbook": WB, "sheet": SHEET, "start": {"type": "string"}, "rows": ROWS,
                 "bold_first_row": {"type": "boolean"}},
                ["workbook", "rows"]),
        McpTool("set_cells", "Set cells",
                'Set scattered cells: {"B2": 42, "D7": "=SUM(D2:D6)"}. An empty string clears '
                "a cell. Returns the formulas' results.", set_cells,
                {"workbook": WB, "sheet": SHEET,
                 "cells": {"type": "object", "additionalProperties": {}}},
                ["workbook", "cells"]),
        McpTool("clear_range", "Clear cells", "Empty a range of cells.", clear_range,
                {"workbook": WB, "sheet": SHEET, "range": rng,
                 "formatting": {"type": "boolean", "description": "Clear formatting too"}},
                ["workbook", "range"]),
        McpTool("format_cells", "Format cells",
                "Bold/italic, alignment, number format (number, integer, percent, currency, "
                "date, text, general) or column width (px) for a range.", format_cells,
                {"workbook": WB, "sheet": SHEET, "range": rng,
                 "bold": {"type": "boolean"}, "italic": {"type": "boolean"},
                 "align": {"type": "string", "enum": list(book.ALIGNS)},
                 "number_format": {"type": "string", "enum": list(book.FORMATS)},
                 "column_width": {"type": "integer"}},
                ["workbook", "range"]),
        McpTool("add_sheet", "Add a sheet", "Add a sheet (tab), optionally with rows from A1.",
                add_sheet, {"workbook": WB, "name": {"type": "string"}, "rows": ROWS},
                ["workbook", "name"]),
        McpTool("rename_sheet", "Rename a sheet",
                "Rename a sheet; formulas that refer to it are updated.", rename_sheet,
                {"workbook": WB, "sheet": SHEET, "new_name": {"type": "string"}},
                ["workbook", "sheet", "new_name"]),
        McpTool("delete_sheet", "Delete a sheet",
                "Delete a sheet (it stays in the workbook's history).", delete_sheet,
                {"workbook": WB, "sheet": SHEET}, ["workbook", "sheet"]),
        McpTool("rename_workbook", "Rename a workbook", "Change a workbook's title.",
                rename_workbook, {"workbook": WB, "title": {"type": "string"}},
                ["workbook", "title"]),
        McpTool("calculate", "Calculate",
                "Work out a formula against a workbook without writing it anywhere, e.g. "
                '"=AVERAGEIF(A2:A99, \\"North\\", C2:C99)".', calculate,
                {"workbook": WB, "sheet": SHEET, "formula": {"type": "string"}},
                ["workbook", "formula"], read_only=True),
        McpTool("delete_workbook", "Delete a workbook", "Move a workbook to the trash.",
                delete_workbook, {"workbook": WB}, ["workbook"], destructive=True),
    ]  # fmt: skip
