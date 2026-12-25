"""Amy's tools for Sheets (served over MCP at /mcp).

Amy reads sheets as grids of computed values (with the formulas listed), and writes blocks
of rows or single cells; formulas start with "=" and are computed here, so what Amy reads back
is what the user sees. Every change is a revision by "amy"; only deleting a workbook asks first.
"""

import time
import uuid

from amy_common import charts
from amy_common.files import FileError, sort_rows
from amy_common.identity import AccessError, current
from amy_common.mcp import McpTool, ToolFailed

from app import book, calc, numfmt, structure
from app.book import BookError
from app.formulas import Err, Workbook, addr, col_name, parse_ref
from app.service import Workbooks

INSTRUCTIONS = (
    "The user's spreadsheets (workbooks with sheets of cells, like Excel or Google Sheets). Find "
    "them with list_workbooks and read a sheet with read_sheet: you get the computed values as "
    "a grid with column letters and row numbers, plus the formulas. Write with write_cells (a "
    "block of rows from a start cell) or set_cells (scattered cells). Text starting with = is a "
    "formula (SUM, AVERAGE, IF, VLOOKUP, XLOOKUP, SUMIF, COUNTIF, ROUND, TODAY... and A1:B9 "
    "ranges, Sheet2!A1 references); prefer formulas over typing computed numbers, so the sheet "
    "stays live. Rows and columns can be inserted and deleted (formulas follow), ranges "
    "sorted and filtered, and charts placed on a sheet from a range. Every change is saved "
    "as a revision the user can undo."
)

READ_CELLS = 2500
LIST_ORDER = {
    "sort": {
        "type": "string",
        "enum": ["updated", "name", "updated_by"],
        "description": "Order: updated (default, newest first), name, or updated_by",
    },
    "dir": {
        "type": "string",
        "enum": ["asc", "desc"],
        "description": "Direction (optional; newest first and A to Z by default)",
    },
}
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


def tools(books: Workbooks, sharing=None) -> list[McpTool]:
    def me():
        """The person Amy is working for, or None for the app's key (sees everything)."""
        a = current()
        return None if a.service or a.bot else a

    def seen(rows: list[dict]) -> list[dict]:
        ids = sharing.visible(me()) if sharing is not None else None
        return rows if ids is None else [r for r in rows if r["id"] in ids]

    def allowed(item_id: str, need: str) -> None:
        if sharing is None:
            return
        try:
            sharing.require(item_id, me(), need)
        except AccessError as exc:
            raise ToolFailed(str(exc)) from exc

    def get(args: dict, need: str = "editor") -> dict:
        ref = str(args.get("workbook") or "")
        wb = books.find(ref)
        if wb is not None and sharing is not None and sharing.role(wb["id"], me()) is None:
            wb = None
        if wb is None:
            mine = seen(books.db.list_workbooks(limit=50))[:8]
            recent = ", ".join(f'"{w["title"]}"' for w in mine)
            raise ToolFailed(
                f'No workbook "{ref}". Use list_workbooks to find it'
                + (f" (recent: {recent})." if recent else "; there are no workbooks yet.")
            )
        allowed(wb["id"], need)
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
        vals = calc.values(saved)[sheet_id]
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
        order = args.get("sort") or None
        found = (
            books.db.search(query, limit=200)
            if query
            else books.db.list_workbooks(limit=2000 if order else 500)
        )
        try:
            found = sort_rows(seen(found), order, args.get("dir") or None)[:25]
        except FileError as exc:
            raise ToolFailed(str(exc)) from exc
        if not found:
            return "No workbooks match." if query else "There are no workbooks yet."
        return "\n".join(
            f'- "{w["title"]}" (id {w["id"]}), updated {_ago(w["updated_at"])} by '
            f"{_who(w['updated_by'])}"
            for w in found
        )

    async def read_sheet(args: dict) -> str:
        wb = get(args, "viewer")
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
        book.ensure(wb["data"])
        extras = []
        if sheet["freeze"]["rows"] or sheet["freeze"]["cols"]:
            extras.append(
                f"frozen: {sheet['freeze']['rows']} row(s), {sheet['freeze']['cols']} column(s)"
            )
        if sheet["merges"]:
            extras.append("merged: " + ", ".join(sheet["merges"][:20]))
        if sheet["filter"]:
            hidden = structure.hidden_rows(sheet, calc.values(wb)[sheet["id"]])
            extras.append(f"filter on {sheet['filter']['range']} hides {len(hidden)} row(s) in the grid "
                          "(all rows are shown here)")  # fmt: skip
        if sheet["cf"]:
            extras.append(f"{len(sheet['cf'])} conditional format(s)")
        for rule in sheet["validation"][:20]:
            items = book.list_items(wb["data"], sheet, rule) if rule["type"] == "list" else None
            how = "refuses anything else" if rule["reject"] else "flags anything else"
            extras.append(f"{rule['range']} takes {book.describe_rule(rule, items)} ({how})")
        if sheet["charts"]:
            extras.append(
                "charts: "
                + ", ".join(f'"{c["title"] or c["type"]}" ({c["range"]})' for c in sheet["charts"])
            )
        if extras:
            head.append("Also: " + "; ".join(extras))
        if rng is None:
            return "\n".join(head) + "\n\n(empty sheet)"
        top, left, bottom, right = rng
        cut = ""
        if (bottom - top + 1) * (right - left + 1) > READ_CELLS:
            width = right - left + 1
            bottom = top + max(1, READ_CELLS // width) - 1
            cut = (f"\n\n[…more rows below {bottom + 1}. Read further with range, e.g. "
                   f"{addr(bottom + 1, left)}:{addr(min(bottom + 200, rng[2]), right)}.]")  # fmt: skip
        vals = calc.values(wb)[sheet["id"]]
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
        shared = sharing.claim_made(wb["id"], current()) if sharing is not None else None
        sheets = ", ".join(f'"{n}"' for n in names)
        also = f" Shared with {shared}." if shared else ""
        return f'Created "{wb["title"]}" (id {wb["id"]}) with sheets: {sheets}.{also}'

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
            nf = str(args["number_format"]).strip()
            if nf in book.FORMATS and nf != "custom":
                style["nf"] = nf
            elif numfmt.valid(nf):
                style["nf"], style["fmt"] = "custom", nf[:100]
            else:
                raise ToolFailed(
                    "number_format is one of: "
                    + ", ".join(book.FORMATS[:-1])
                    + ', or an Excel pattern like #,##0.0 "kg" (words in quotes).'
                )
        for key, name in (("bg", "background"), ("color", "text_color")):
            if name in args:
                if args[name] and not book.HEX.match(str(args[name])):
                    raise ToolFailed(f"{name} is a color like #1baf7a (or empty to remove it).")
                style[key] = str(args[name]).lower() if args[name] else None
        ops: list[dict] = []
        if style:
            cells = {
                addr(r, c): style for r in range(top, bottom + 1) for c in range(left, right + 1)
            }
            ops.append({"op": "style", "sheet": sheet["id"], "cells": cells})
        if args.get("borders"):
            color = args.get("border_color")
            if color and not book.HEX.match(str(color)):
                raise ToolFailed("border_color is a color like #000000.")
            try:
                cells = book.border_styles(rng, args["borders"], args.get("border_line") or "thin",
                                           str(color).lower() if color else None)  # fmt: skip
            except BookError as exc:
                raise ToolFailed(str(exc)) from exc
            ops.append({"op": "style", "sheet": sheet["id"], "cells": cells})
        if args.get("column_width"):
            for c in range(left, right + 1):
                ops.append({"op": "width", "sheet": sheet["id"], "col": col_name(c),
                            "px": int(args["column_width"])})  # fmt: skip
        if not ops:
            raise ToolFailed(
                "Say what to change: bold, italic, align, number_format, background, text_color, "
                "borders or column_width."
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
        wb = get(args, "viewer")
        sheet = sheet_of(wb, args)
        formula = str(args.get("formula") or "").strip().lstrip("=")
        if not formula:
            raise ToolFailed('Give a formula, like "=AVERAGE(B2:B40)".')
        engine = Workbook({s["name"]: s["cells"] for s in wb["data"]["sheets"]})
        value = engine.evaluate(formula, sheet["name"])
        if hasattr(value, "rows"):
            value = value.rows[0][0] if value.rows and value.rows[0] else None
        shown = book.shown(value, None)
        if isinstance(value, Err):
            return f"={formula} gives the error {shown}."
        return f"={formula} = {shown}"

    async def delete_workbook(args: dict) -> str:
        wb = get(args)
        books.trash(wb["id"])
        return f'Moved "{wb["title"]}" to the trash (the user can restore it for 30 days).'

    def shape(kind: str, label: str):
        async def run(args: dict) -> str:
            wb = get(args)
            sheet = sheet_of(wb, args)
            count = int(args.get("count") or 1)
            if kind.endswith("rows"):
                at = args.get("row")
                if not isinstance(at, int) or at < 1:
                    raise ToolFailed("row is a row number (1 is the first row).")
                index, where = at - 1, f"row {at}"
            else:
                letter = str(args.get("column") or "").upper()
                if not parse_ref(f"{letter}1"):
                    raise ToolFailed("column is a column letter, like C.")
                index, where = parse_ref(f"{letter}1")[1], f"column {letter}"
            edit(
                wb,
                [{"op": kind, "sheet": sheet["id"], "at": index, "count": count}],
                f"{label} at {where}",
            )
            moved = "inserted before" if kind.startswith("insert") else "deleted from"
            return (f"{count} {'row' if kind.endswith('rows') else 'column'}(s) {moved} {where} in "
                    f'"{sheet["name"]}"; formulas that pointed past it were updated.')  # fmt: skip

        return run

    async def sort_range(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        by = []
        for b in args.get("by") or []:
            col = str((b or {}).get("column") or "").upper()
            if not parse_ref(f"{col}1"):
                raise ToolFailed('Sort by columns: [{"column": "C", "descending": true}].')
            by.append({"col": col, "desc": bool(b.get("descending"))})
        rng_text = str(args.get("range") or "")
        edit(wb, [{"op": "sort", "sheet": sheet["id"], "range": rng_text, "by": by,
                   "header": bool(args.get("has_header"))}], f"Sorted {rng_text.upper()}")  # fmt: skip
        keys = ", ".join(f"{b['col']} {'descending' if b['desc'] else 'ascending'}" for b in by)
        return f'Sorted {rng_text.upper()} in "{sheet["name"]}" by {keys}.'

    async def set_filter(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        crit = {}
        for c in args.get("conditions") or []:
            col = str((c or {}).get("column") or "").upper()
            item = {k: c[k] for k in ("values", "contains", "op", "value") if k in c}
            crit[col] = item
        saved = edit(wb, [{"op": "set_filter", "sheet": sheet["id"], "range": args.get("range"),
                           "criteria": crit}], "Set a filter")  # fmt: skip
        s2 = next(x for x in saved["data"]["sheets"] if x["id"] == sheet["id"])
        hidden = structure.hidden_rows(s2, calc.values(saved)[sheet["id"]])
        return (f"Filter set on {s2['filter']['range']}: the grid hides {len(hidden)} row(s). "
                "The data is unchanged; read_sheet still shows every row.")  # fmt: skip

    async def clear_filter(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        edit(wb, [{"op": "clear_filter", "sheet": sheet["id"]}], "Cleared the filter")
        return f'Cleared the filter on "{sheet["name"]}".'

    async def freeze_panes(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        rows, cols = int(args.get("rows") or 0), int(args.get("columns") or 0)
        edit(
            wb, [{"op": "freeze", "sheet": sheet["id"], "rows": rows, "cols": cols}], "Froze panes"
        )
        return (
            f"Froze {rows} row(s) and {cols} column(s)." if rows or cols else "Unfroze the panes."
        )

    async def merge_cells(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        rng_text = str(args.get("range") or "")
        op = "unmerge" if args.get("unmerge") else "merge"
        edit(
            wb,
            [{"op": op, "sheet": sheet["id"], "range": rng_text}],
            f"{op.title()}d {rng_text.upper()}",
        )
        return f"{op.title()}d {rng_text.upper()}." + (
            "" if op == "unmerge" else " Only the top-left cell keeps its content."
        )

    async def add_conditional_format(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        rule = {
            k: args[k] for k in ("range", "type", "value", "value2", "low", "high") if k in args
        }
        style = {k: args[k] for k in ("background", "text_color", "bold") if k in args}
        rule["style"] = {
            "bg": style.get("background"),
            "color": style.get("text_color"),
            "b": style.get("bold"),
        }
        edit(
            wb,
            [{"op": "add_cf", "sheet": sheet["id"], "rule": rule}],
            f"Conditional format on {args.get('range')}",
        )
        return f"Added a {args.get('type')} rule on {str(args.get('range')).upper()}."

    async def add_validation(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        rule = {k: args[k] for k in ("range", "type", "items", "source", "op", "value", "value2",
                                     "reject", "message") if k in args}  # fmt: skip
        edit(
            wb,
            [{"op": "add_validation", "sheet": sheet["id"], "rule": rule}],
            f"Validation on {args.get('range')}",
        )
        saved = get(args)
        added = sheet_of(saved, args)["validation"][-1]
        items = book.list_items(saved["data"], sheet_of(saved, args), added)
        how = "refused" if added["reject"] else "flagged"
        return (
            f"{added['range']} now takes {book.describe_rule(added, items)}; "
            f"anything else typed there is {how}."
        )

    async def clear_validation(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        edit(
            wb,
            [{"op": "clear_validation", "sheet": sheet["id"], "range": args.get("range")}],
            "Cleared validation",
        )
        return "Cleared validation" + (
            f" on {args['range'].upper()}." if args.get("range") else "."
        )

    async def clear_conditional_formats(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        edit(
            wb,
            [{"op": "clear_cf", "sheet": sheet["id"], "range": args.get("range")}],
            "Cleared conditional formats",
        )
        return "Cleared conditional formats" + (
            f" on {args['range'].upper()}." if args.get("range") else "."
        )

    async def add_chart(args: dict) -> str:
        wb = get(args)
        sheet = sheet_of(wb, args)
        cid = uuid.uuid4().hex[:8]
        chart = {"id": cid, "type": args.get("type") or "bar", "range": args.get("range"),
                 "title": args.get("title"), "anchor": args.get("anchor"),
                 "series_in": args.get("series_in"), "header": args.get("has_header", True)}  # fmt: skip
        saved = edit(
            wb, [{"op": "add_chart", "sheet": sheet["id"], "chart": chart}], "Added a chart"
        )
        s2 = next(x for x in saved["data"]["sheets"] if x["id"] == sheet["id"])
        spec = next(c for c in s2["charts"] if c["id"] == cid)
        from app import sheetcharts

        labels, series = sheetcharts.data(spec, calc.values(saved)[sheet["id"]])
        what = ", ".join(x["name"] for x in series[:8]) or "no numbers yet"
        return (f'Added a {spec["type"]} chart (id {cid}) at {spec["anchor"]} on "{sheet["name"]}", '
                f"from {spec['range']}: {len(labels)} label(s), series {what}. It redraws when the data changes.")  # fmt: skip

    async def list_charts(args: dict) -> str:
        wb = get(args, "viewer")
        book.ensure(wb["data"])
        out = []
        for s in wb["data"]["sheets"]:
            for c in s["charts"]:
                out.append(
                    f'- id {c["id"]}: {c["type"]} "{c["title"]}" on "{s["name"]}" from {c["range"]} at {c["anchor"]}'
                )
        return "\n".join(out) or "There are no charts in this workbook."

    async def delete_chart(args: dict) -> str:
        wb = get(args)
        book.ensure(wb["data"])
        cid = str(args.get("chart") or "")
        for s in wb["data"]["sheets"]:
            if any(c["id"] == cid for c in s["charts"]):
                edit(wb, [{"op": "delete_chart", "sheet": s["id"], "id": cid}], "Deleted a chart")
                return f"Deleted chart {cid}."
        raise ToolFailed(f"No chart {cid}; list_charts shows their ids.")

    rng = {"type": "string", "description": "Cells like A1:D20"}
    row = {"type": "integer", "description": "Row number (1 is the first row)"}
    column = {"type": "string", "description": "Column letter, like C"}
    count = {"type": "integer", "description": "How many (default 1)"}
    color = {"type": "string", "description": "Hex color like #1baf7a"}
    shape_tools = [
        McpTool(
            "insert_rows",
            "Insert rows",
            "Insert empty rows before a row. Formulas that point at rows below it are updated.",
            shape("insert_rows", "Inserted rows"),
            {"workbook": WB, "sheet": SHEET, "row": row, "count": count},
            ["workbook", "row"],
        ),
        McpTool(
            "delete_rows",
            "Delete rows",
            "Delete rows starting at a row. Formulas follow; references "
            "to deleted cells become #REF!.",
            shape("delete_rows", "Deleted rows"),
            {"workbook": WB, "sheet": SHEET, "row": row, "count": count},
            ["workbook", "row"],
        ),
        McpTool(
            "insert_columns",
            "Insert columns",
            "Insert empty columns before a column. Formulas follow.",
            shape("insert_cols", "Inserted columns"),
            {"workbook": WB, "sheet": SHEET, "column": column, "count": count},
            ["workbook", "column"],
        ),
        McpTool(
            "delete_columns",
            "Delete columns",
            "Delete columns starting at a column. Formulas follow; "
            "references to deleted cells become #REF!.",
            shape("delete_cols", "Deleted columns"),
            {"workbook": WB, "sheet": SHEET, "column": column, "count": count},
            ["workbook", "column"],
        ),
        McpTool(
            "sort_range",
            "Sort a range",
            "Sort a range's rows by one or more columns (numbers, then "
            "text, then blanks). Set has_header to keep the first row in place.",
            sort_range,
            {
                "workbook": WB,
                "sheet": SHEET,
                "range": rng,
                "has_header": {"type": "boolean"},
                "by": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"column": column, "descending": {"type": "boolean"}},
                        "required": ["column"],
                    },
                },
            },
            ["workbook", "range", "by"],
        ),
        McpTool(
            "set_filter",
            "Filter rows",
            "Hide rows of a range in the grid (its first row is the header): "
            "per column, keep certain values, text containing something, or a comparison like "
            '{"column": "C", "op": ">", "value": 100}. Data is not changed.',
            set_filter,
            {
                "workbook": WB,
                "sheet": SHEET,
                "range": rng,
                "conditions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "column": column,
                            "values": {"type": "array", "items": {"type": "string"}},
                            "contains": {"type": "string"},
                            "op": {"type": "string", "enum": list(structure.OPS)},
                            "value": {},
                        },
                        "required": ["column"],
                    },
                },
            },
            ["workbook", "range"],
        ),
        McpTool(
            "clear_filter",
            "Clear the filter",
            "Show every row again.",
            clear_filter,
            {"workbook": WB, "sheet": SHEET},
            ["workbook"],
        ),
        McpTool(
            "freeze_panes",
            "Freeze panes",
            "Keep the top rows and/or left columns in view while scrolling (0 and 0 unfreezes).",
            freeze_panes,
            {
                "workbook": WB,
                "sheet": SHEET,
                "rows": {"type": "integer"},
                "columns": {"type": "integer"},
            },
            ["workbook"],
        ),
        McpTool(
            "merge_cells",
            "Merge cells",
            "Merge a range into one cell (only the top-left content is kept), or unmerge it.",
            merge_cells,
            {"workbook": WB, "sheet": SHEET, "range": rng, "unmerge": {"type": "boolean"}},
            ["workbook", "range"],
        ),
        McpTool(
            "add_conditional_format",
            "Highlight cells",
            "Color cells by a rule: greater, less, greater_equal, less_equal, equal, not_equal, "
            "between or not_between (value, value2), text_contains, blank, not_blank, or "
            "color_scale (low and high colors from the smallest to the largest number).",
            add_conditional_format,
            {
                "workbook": WB,
                "sheet": SHEET,
                "range": rng,
                "type": {"type": "string", "enum": list(book.CF_TYPES)},
                "value": {},
                "value2": {},
                "background": color,
                "text_color": color,
                "bold": {"type": "boolean"},
                "low": color,
                "high": color,
            },
            ["workbook", "range", "type"],
        ),
        McpTool(
            "add_validation",
            "Limit what cells take",
            "Make a range take only some input: a dropdown list (items, or source: a range "
            "like Lists!A1:A9 whose values are the choices), number, whole, date (YYYY-MM-DD) or "
            "text_length compared with op and value (value2 for between). reject (default true) "
            "refuses anything else; false only flags it. message is what people see instead.",
            add_validation,
            {
                "workbook": WB,
                "sheet": SHEET,
                "range": rng,
                "type": {"type": "string", "enum": list(book.DV_TYPES)},
                "items": {"type": "array", "items": {"type": "string"}},
                "source": {"type": "string"},
                "op": {"type": "string", "enum": list(book.COMPARE)},
                "value": {},
                "value2": {},
                "reject": {"type": "boolean"},
                "message": {"type": "string"},
            },
            ["workbook", "range", "type"],
        ),
        McpTool(
            "clear_validation",
            "Stop limiting cells",
            "Remove validation rules touching a range, or all of a sheet's.",
            clear_validation,
            {"workbook": WB, "sheet": SHEET, "range": rng},
            ["workbook"],
        ),
        McpTool(
            "clear_conditional_formats",
            "Clear highlighting",
            "Remove conditional formats touching a range, or all of a sheet's.",
            clear_conditional_formats,
            {"workbook": WB, "sheet": SHEET, "range": rng},
            ["workbook"],
        ),
        McpTool(
            "add_chart",
            "Add a chart",
            "Place a chart on a sheet, drawn from a range and redrawn when "
            "it changes. With series in columns, the first row names the series and a first column "
            "of text gives the labels. Types: " + ", ".join(charts.KINDS) + ".",
            add_chart,
            {
                "workbook": WB,
                "sheet": SHEET,
                "range": rng,
                "type": {"type": "string", "enum": list(charts.KINDS)},
                "title": {"type": "string"},
                "anchor": {"type": "string", "description": "Top-left cell, like F2"},
                "series_in": {"type": "string", "enum": ["columns", "rows"]},
                "has_header": {
                    "type": "boolean",
                    "description": "First row holds series names (default true)",
                },
            },
            ["workbook", "range"],
        ),
        McpTool(
            "list_charts",
            "List charts",
            "The charts in a workbook, with their ids and ranges.",
            list_charts,
            {"workbook": WB},
            ["workbook"],
            read_only=True,
        ),
        McpTool(
            "delete_chart",
            "Delete a chart",
            "Remove a chart from its sheet.",
            delete_chart,
            {
                "workbook": WB,
                "chart": {"type": "string", "description": "Chart id from list_charts"},
            },
            ["workbook", "chart"],
        ),
    ]
    return shape_tools + [
        McpTool("list_workbooks", "Find workbooks",
                "List the user's spreadsheets, most recently changed first (or sorted by name or "
                "by who changed them last), or find them by words in their title or cells.",
                list_workbooks,
                {"query": {"type": "string", "description": "Words to look for (optional)"},
                 **LIST_ORDER},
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
                "date, text, general, or an Excel pattern like #,##0.0 \"kg\" or d mmm yyyy), "
                "background and text colors, borders (all, outer, inner, top, bottom, left, "
                "right or none; border_line thin, medium, thick, dashed, dotted or double) or "
                "column width (px) for a range.", format_cells,
                {"workbook": WB, "sheet": SHEET, "range": rng,
                 "bold": {"type": "boolean"}, "italic": {"type": "boolean"},
                 "align": {"type": "string", "enum": list(book.ALIGNS)},
                 "number_format": {"type": "string"},
                 "background": color, "text_color": color,
                 "borders": {"type": "string", "enum": list(book.BORDER_PLACES)},
                 "border_line": {"type": "string", "enum": list(book.BORDERS)},
                 "border_color": color,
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
