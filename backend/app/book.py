"""A workbook's content and the edits on it, shared by the grid and Amy's tools.

    {"sheets": [{"id", "name", "rows", "cols",
                 "cells":  {"A1": "what was typed", ...},
                 "styles": {"A1": {"b": true, "i": true, "align": "center", "nf": "currency"}},
                 "widths": {"A": 160}}]}

Cells keep exactly what was typed (formulas start with "="); values are computed on the
server by ``app.formulas`` and sent alongside. Edits are small operations applied to the
latest version, so the grid and Amy can work on the same workbook at once without conflicts:
only the same cell, changed by both, ends with whoever wrote last.
"""

import copy
import re
import uuid

from app import formulas
from app.formulas import addr, col_index, col_name, parse_input, parse_range, parse_ref

DEFAULT_ROWS, DEFAULT_COLS = 100, 26
MAX_CELLS = 200_000
MAX_SHEETS = 50
MAX_INPUT = 10_000
FORMATS = ("general", "number", "integer", "percent", "currency", "date", "text")
ALIGNS = ("left", "center", "right")
SHEET_NAME = re.compile(r"^[^\[\]:*?/\\']{1,60}$")


class BookError(ValueError):
    """An edit that doesn't fit the workbook; the message says why."""


def _sid() -> str:
    return uuid.uuid4().hex[:8]


def new_sheet(name: str) -> dict:
    return {"id": _sid(), "name": name, "rows": DEFAULT_ROWS, "cols": DEFAULT_COLS,
            "cells": {}, "styles": {}, "widths": {}}  # fmt: skip


def new_book(names: list[str] | None = None) -> dict:
    return {"sheets": [new_sheet(n) for n in (names or ["Sheet1"])]}


def normalize(data: dict) -> dict:
    """A clean copy of workbook data from outside (imports, restores): bad parts dropped."""
    sheets = []
    seen: set[str] = set()
    for raw in (data or {}).get("sheets", [])[:MAX_SHEETS]:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()[:60] or f"Sheet{len(sheets) + 1}"
        name = re.sub(r"[\[\]:*?/\\']", "", name) or f"Sheet{len(sheets) + 1}"
        while name.lower() in seen:
            name += " (2)"
        seen.add(name.lower())
        sheet = new_sheet(name)
        sheet["id"] = str(raw.get("id") or sheet["id"])[:16]
        for a, v in (raw.get("cells") or {}).items():
            if parse_ref(a) and isinstance(v, str | int | float | bool) and str(v) != "":
                sheet["cells"][a.upper().replace("$", "")] = str(v)[:MAX_INPUT]
        for a, st in (raw.get("styles") or {}).items():
            if parse_ref(a) and (clean := _style(st)):
                sheet["styles"][a.upper().replace("$", "")] = clean
        for c, w in (raw.get("widths") or {}).items():
            if re.fullmatch(r"[A-Z]{1,2}", str(c)) and isinstance(w, int | float):
                sheet["widths"][c] = max(30, min(800, int(w)))
        _fit(sheet, int(raw.get("rows") or 0), int(raw.get("cols") or 0))
        sheets.append(sheet)
    if not sheets:
        sheets = [new_sheet("Sheet1")]
    return {"sheets": sheets}


def _style(st) -> dict:
    if not isinstance(st, dict):
        return {}
    out: dict = {}
    if st.get("b"):
        out["b"] = True
    if st.get("i"):
        out["i"] = True
    if st.get("align") in ALIGNS:
        out["align"] = st["align"]
    if st.get("nf") in FORMATS and st["nf"] != "general":
        out["nf"] = st["nf"]
    return out


def _fit(sheet: dict, rows: int = 0, cols: int = 0) -> None:
    """Grow the sheet's grid to hold every cell (and at least rows x cols)."""
    r, c = max(DEFAULT_ROWS, rows), max(DEFAULT_COLS, cols)
    for a in sheet["cells"]:
        p = parse_ref(a)
        if p:
            r, c = max(r, p[0] + 1), max(c, p[1] + 1)
    sheet["rows"], sheet["cols"] = min(r, formulas.MAX_ROWS), min(c, formulas.MAX_COLS)


def find_sheet(data: dict, ref: str | None) -> dict:
    """A sheet by id or name (case-insensitive); the first sheet when ``ref`` is empty."""
    sheets = data["sheets"]
    if not ref:
        return sheets[0]
    for s in sheets:
        if s["id"] == ref or s["name"].lower() == str(ref).strip().lower():
            return s
    names = ", ".join(f'"{s["name"]}"' for s in sheets)
    raise BookError(f'No sheet "{ref}". The sheets are: {names}.')


def _name_ok(data: dict, name: str, but: dict | None = None) -> str:
    name = name.strip()
    if not SHEET_NAME.match(name):
        raise BookError("Sheet names are 1-60 characters, without [ ] : * ? / \\ or '.")
    if any(s is not but and s["name"].lower() == name.lower() for s in data["sheets"]):
        raise BookError(f'There is already a sheet named "{name}".')
    return name


def _ref_pattern(name: str) -> re.Pattern:
    quoted = re.escape("'" + name.replace("'", "''") + "'!")
    plain = re.escape(name + "!")
    return re.compile(rf"(?<![\w'.]){plain}|{quoted}", re.I)


def _rename_refs(data: dict, old: str, new: str) -> None:
    """Formulas that point at a renamed sheet follow it (text in quotes is left alone)."""
    pat = _ref_pattern(old)
    target = new + "!" if re.fullmatch(r"[A-Za-z_][\w.]*", new) else "'" + new + "'!"
    for s in data["sheets"]:
        for a, v in s["cells"].items():
            if v.startswith("="):
                parts = re.split(r'("(?:[^"]|"")*")', v)
                s["cells"][a] = "".join(
                    p if i % 2 else pat.sub(lambda _m: target, p) for i, p in enumerate(parts)
                )


def _cell_key(a: str) -> str:
    p = parse_ref(a)
    if p is None:
        raise BookError(f'"{a}" isn\'t a cell address (like B3).')
    return addr(*p)


def apply(data: dict, ops: list[dict]) -> dict:
    """A new workbook with the operations applied, in order. Raises BookError."""
    data = copy.deepcopy(data)
    for op in ops:
        kind = op.get("op")
        if kind == "set":  # {"sheet", "cells": {"A1": "raw" | null}}
            sheet = find_sheet(data, op.get("sheet"))
            for a, v in (op.get("cells") or {}).items():
                key = _cell_key(a)
                text = "" if v is None else str(v)
                if len(text) > MAX_INPUT:
                    raise BookError(f"{key} is too long ({MAX_INPUT} characters at most).")
                if text == "":
                    sheet["cells"].pop(key, None)
                else:
                    sheet["cells"][key] = text
                    # Typing "12%", "$5" or a date also picks the matching number format.
                    if (nf := auto_format(text)) and "nf" not in sheet["styles"].get(key, {}):
                        sheet["styles"][key] = {**sheet["styles"].get(key, {}), "nf": nf}
            _fit(sheet, sheet["rows"], sheet["cols"])
        elif kind == "style":  # {"sheet", "cells": {"A1": {...} | null}, "merge": true}
            sheet = find_sheet(data, op.get("sheet"))
            for a, st in (op.get("cells") or {}).items():
                key = _cell_key(a)
                merged = {**sheet["styles"].get(key, {}), **(st or {})} if st else {}
                if op.get("merge", True) and st:
                    for k, v in st.items():
                        if v in (None, False, "general"):
                            merged.pop(k, None)
                clean = _style(merged)
                if clean:
                    sheet["styles"][key] = clean
                else:
                    sheet["styles"].pop(key, None)
        elif kind == "width":  # {"sheet", "col": "B", "px": 140}
            sheet = find_sheet(data, op.get("sheet"))
            col = str(op.get("col") or "").upper()
            if not re.fullmatch(r"[A-Z]{1,2}", col):
                raise BookError("Give a column letter.")
            sheet["widths"][col] = max(30, min(800, int(op.get("px") or 100)))
        elif kind == "grow":  # {"sheet", "rows", "cols"}
            sheet = find_sheet(data, op.get("sheet"))
            _fit(sheet, int(op.get("rows") or 0), int(op.get("cols") or 0))
        elif kind == "add_sheet":  # {"name", "id"?}
            if len(data["sheets"]) >= MAX_SHEETS:
                raise BookError(f"A workbook holds at most {MAX_SHEETS} sheets.")
            name = _name_ok(data, str(op.get("name") or f"Sheet{len(data['sheets']) + 1}"))
            sheet = new_sheet(name)
            if op.get("id"):
                sheet["id"] = str(op["id"])[:16]
            data["sheets"].append(sheet)
        elif kind == "rename_sheet":  # {"sheet", "name"}
            sheet = find_sheet(data, op.get("sheet"))
            new = _name_ok(data, str(op.get("name") or ""), but=sheet)
            old, sheet["name"] = sheet["name"], new
            _rename_refs(data, old, new)
        elif kind == "delete_sheet":  # {"sheet"}
            sheet = find_sheet(data, op.get("sheet"))
            if len(data["sheets"]) == 1:
                raise BookError("A workbook needs at least one sheet.")
            data["sheets"].remove(sheet)
        elif kind == "move_sheet":  # {"sheet", "to": index}
            sheet = find_sheet(data, op.get("sheet"))
            data["sheets"].remove(sheet)
            to = max(0, min(len(data["sheets"]), int(op.get("to") or 0)))
            data["sheets"].insert(to, sheet)
        else:
            raise BookError(f"Unknown operation {kind!r}.")
    if sum(len(s["cells"]) for s in data["sheets"]) > MAX_CELLS:
        raise BookError(f"A workbook holds at most {MAX_CELLS:,} filled cells.")
    return data


# ---- reading ----


def values(data: dict) -> dict[str, dict[str, object]]:
    """Every filled cell's computed value, by sheet id."""
    by_name = formulas.compute({s["name"]: s["cells"] for s in data["sheets"]})
    return {s["id"]: by_name[s["name"]] for s in data["sheets"]}


def text(data: dict) -> str:
    """Words in the workbook, for search: sheet names and every typed value but formulas."""
    parts = []
    for s in data["sheets"]:
        parts.append(s["name"])
        parts += [v for v in s["cells"].values() if not v.startswith("=")]
    return " ".join(parts)[:100_000]


def used_range(sheet: dict) -> tuple[int, int, int, int] | None:
    cells = [p for a in sheet["cells"] if (p := parse_ref(a))]
    if not cells:
        return None
    return (min(r for r, _ in cells), min(c for _, c in cells),
            max(r for r, _ in cells), max(c for _, c in cells))  # fmt: skip


def range_of(sheet: dict, text: str | None) -> tuple[int, int, int, int] | None:
    if not text:
        return used_range(sheet)
    rng = parse_range(text)
    if rng is None:
        raise BookError(f'"{text}" isn\'t a range (like A1:D20).')
    return rng


def block(data: dict, start: str, rows: list[list]) -> dict[str, str | None]:
    """Cells for a block of rows written from ``start`` (None leaves a cell, "" clears it)."""
    origin = parse_ref(start)
    if origin is None:
        raise BookError(f'"{start}" isn\'t a cell address (like A1).')
    if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
        raise BookError('Give rows as a list of lists: [["Name", "Total"], ["Ann", 12]].')
    out: dict[str, str | None] = {}
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            if v is None:
                continue
            if origin[0] + i >= formulas.MAX_ROWS or origin[1] + j >= formulas.MAX_COLS:
                raise BookError("That goes past the last row or column.")
            if isinstance(v, bool):
                v = "TRUE" if v else "FALSE"
            elif isinstance(v, float) and v.is_integer():
                v = int(v)
            out[addr(origin[0] + i, origin[1] + j)] = str(v)
    return out


def shown(value, style: dict | None) -> str:
    return formulas.display(value, (style or {}).get("nf"))


def auto_format(raw: str) -> str | None:
    """The number format typing this suggests ("12%" -> percent), if any."""
    if raw.startswith("="):
        return None
    return parse_input(raw)[1]


__all__ = ["BookError", "apply", "block", "col_index", "col_name", "find_sheet", "new_book",
           "normalize", "range_of", "shown", "text", "used_range", "values"]  # fmt: skip
