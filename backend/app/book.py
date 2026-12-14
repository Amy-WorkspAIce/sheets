"""A workbook's content and the edits on it, shared by the grid and Amy's tools.

    {"sheets": [{"id", "name", "rows", "cols",
                 "cells":  {"A1": "what was typed", ...},
                 "styles": {"A1": {"b": true, "i": true, "align": "center", "nf": "currency"}},
                 "widths": {"A": 160},
                 "merges": ["A1:C1"], "freeze": {"rows": 1, "cols": 0},
                 "filter": {"range": "A1:D40", "criteria": {"B": {"values": ["North"]}}} | None,
                 "cf": [{"id", "range", "type", "value", "value2", "style", "low", "high"}],
                 "charts": [{"id", "type", "range", "title", "anchor", "width", "height",
                             "series_in", "header"}]}]}

Cells keep exactly what was typed (formulas start with "="); values are computed on the
server by ``app.formulas`` and sent alongside. Edits are small operations applied to the
latest version, so the grid and Amy can work on the same workbook at once without conflicts:
only the same cell, changed by both, ends with whoever wrote last.
"""

import copy
import re
import uuid

from amy_common import charts

from app import formulas, structure
from app.formulas import addr, col_index, col_name, parse_input, parse_range, parse_ref
from app.structure import parse_range_text, range_text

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
            "cells": {}, "styles": {}, "widths": {}, **_extras()}  # fmt: skip


def _extras() -> dict:
    return {"merges": [], "freeze": {"rows": 0, "cols": 0}, "filter": None, "cf": [], "charts": []}


def ensure(data: dict) -> dict:
    """Fill in the parts workbooks saved before v0.2 don't have."""
    for s in data.get("sheets", []):
        for k, v in _extras().items():
            s.setdefault(k, v)
    return data


# ---- the sheet's extras, checked ----

CF_TYPES = ("greater", "less", "between", "equal", "text_contains", "blank", "not_blank",
            "color_scale")  # fmt: skip
SERIES_IN = ("columns", "rows")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_RULES, MAX_CHARTS, MAX_MERGES = 100, 20, 1000


def _range(text, what: str = "range") -> tuple[int, int, int, int]:
    rng = parse_range_text(str(text or ""))
    if rng is None:
        raise BookError(f'"{text}" isn\'t a {what} (like A1:D20).')
    return rng


def _overlap(a, b) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def _merges(items) -> list[str]:
    out: list[tuple] = []
    for m in (items or [])[:MAX_MERGES]:
        rng = parse_range_text(str(m))
        if rng and (rng[0], rng[1]) != (rng[2], rng[3]) and not any(_overlap(rng, o) for o in out):
            out.append(rng)
    return [range_text(r) for r in out]


def _freeze(fz) -> dict:
    fz = fz if isinstance(fz, dict) else {}
    try:
        return {"rows": max(0, min(50, int(fz.get("rows") or 0))),
                "cols": max(0, min(20, int(fz.get("cols") or 0)))}  # fmt: skip
    except (TypeError, ValueError) as exc:
        raise BookError("Freeze takes a number of rows and columns.") from exc


def _color(v, what: str) -> str | None:
    if v in (None, ""):
        return None
    if not HEX.match(str(v)):
        raise BookError(f"{what} is a color like #1baf7a.")
    return str(v).lower()


def cf_rule(rule) -> dict:
    if not isinstance(rule, dict):
        raise BookError("A conditional format is an object with range, type and style.")
    rng = _range(rule.get("range"))
    kind = rule.get("type")
    if kind not in CF_TYPES:
        raise BookError(f"type is one of: {', '.join(CF_TYPES)}.")
    out: dict = {"id": str(rule.get("id") or _sid())[:16], "range": range_text(rng), "type": kind}
    if kind in ("greater", "less", "equal", "between", "text_contains"):
        if rule.get("value") in (None, ""):
            raise BookError(f"A {kind} rule needs a value.")
        out["value"] = (
            structure.criterion_value(rule["value"])
            if kind != "text_contains"
            else str(rule["value"])[:200]
        )
    if kind == "between":
        if rule.get("value2") in (None, ""):
            raise BookError("A between rule needs value and value2.")
        out["value2"] = structure.criterion_value(rule["value2"])
    if kind == "color_scale":
        out["low"] = _color(rule.get("low"), "low") or "#eb6834"
        out["high"] = _color(rule.get("high"), "high") or "#1baf7a"
    else:
        st = rule.get("style") if isinstance(rule.get("style"), dict) else {}
        style = {k: c for k in ("bg", "color") if (c := _color(st.get(k), k))}
        if st.get("b"):
            style["b"] = True
        if not style:
            style = {"bg": "#e34948", "color": "#ffffff"}
        out["style"] = style
    return out


def chart_spec(ch, current: dict | None = None) -> dict:
    if not isinstance(ch, dict):
        raise BookError("A chart is an object with type and range.")
    base = {**(current or {}), **{k: v for k, v in ch.items() if v is not None}}
    kind = base.get("type") or "bar"
    if kind not in charts.KINDS:
        raise BookError(f"Chart type is one of: {', '.join(charts.KINDS)}.")
    rng = _range(base.get("range"), "range for the chart's data")
    anchor = parse_ref(str(base.get("anchor") or "")) or (rng[0], rng[3] + 2)
    series_in = base.get("series_in") or "columns"
    if series_in not in SERIES_IN:
        raise BookError("series_in is columns or rows.")
    try:
        width = max(200, min(1600, int(base.get("width") or 520)))
        height = max(150, min(1000, int(base.get("height") or 320)))
    except (TypeError, ValueError) as exc:
        raise BookError("width and height are numbers of pixels.") from exc
    return {"id": str(base.get("id") or _sid())[:16], "type": kind, "range": range_text(rng),
            "title": str(base.get("title") or "")[:120], "anchor": addr(*anchor), "width": width,
            "height": height, "series_in": series_in, "header": base.get("header", True) is not False}  # fmt: skip


def filter_spec(flt) -> dict | None:
    if not flt:
        return None
    if not isinstance(flt, dict):
        raise BookError("A filter is an object with a range and criteria per column.")
    rng = _range(flt.get("range"))
    crit = {}
    for letter, c in (flt.get("criteria") or {}).items():
        letter = str(letter).upper()
        if not re.fullmatch(r"[A-Z]{1,2}", letter) or not rng[1] <= col_index(letter) <= rng[3]:
            raise BookError(f"Filter column {letter} isn't in {range_text(rng)}.")
        if not isinstance(c, dict):
            continue
        clean: dict = {}
        if isinstance(c.get("values"), list):
            clean["values"] = [str(v)[:200] for v in c["values"][:1000]]
        if c.get("contains"):
            clean["contains"] = str(c["contains"])[:200]
        if c.get("op") in structure.OPS and c.get("value") not in (None, ""):
            clean["op"], clean["value"] = c["op"], structure.criterion_value(c["value"])
        if clean:
            crit[letter] = clean
    return {"range": range_text(rng), "criteria": crit}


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
        sheet["merges"] = _merges(raw.get("merges"))
        sheet["freeze"] = _freeze(raw.get("freeze"))
        for key, clean, limit in (("cf", cf_rule, MAX_RULES), ("charts", chart_spec, MAX_CHARTS)):
            for item in (raw.get(key) or [])[:limit]:
                try:
                    sheet[key].append(clean(item))
                except BookError:
                    continue
        try:
            sheet["filter"] = filter_spec(raw.get("filter"))
        except BookError:
            sheet["filter"] = None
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
    data = ensure(copy.deepcopy(data))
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
        elif kind in ("insert_rows", "delete_rows", "insert_cols", "delete_cols"):
            # {"sheet", "at": 0-based index, "count"}
            sheet = find_sheet(data, op.get("sheet"))
            axis = "rows" if kind.endswith("rows") else "cols"
            try:
                at, count = int(op.get("at") or 0), int(op.get("count") or 1)
            except (TypeError, ValueError) as exc:
                raise BookError("at and count are numbers.") from exc
            limit = formulas.MAX_ROWS if axis == "rows" else formulas.MAX_COLS
            if not 1 <= count <= 1000 or not 0 <= at < limit:
                raise BookError("Insert or delete 1-1000 rows or columns, inside the sheet.")
            delete = kind.startswith("delete")
            if delete and at >= sheet[axis]:
                raise BookError(
                    f"The sheet has {sheet[axis]} {'rows' if axis == 'rows' else 'columns'}."
                )
            if not delete and sheet[axis] + count > limit:
                raise BookError("That would make the sheet too big.")
            structure.shift_sheet(data, sheet, axis, at, count, delete)
        elif kind == "sort":  # {"sheet", "range", "by": [{"col": "B", "desc": false}], "header"}
            sheet = find_sheet(data, op.get("sheet"))
            rng = _range(op.get("range"))
            by = []
            for b in op.get("by") or []:
                col = b.get("col") if isinstance(b, dict) else b
                c = col_index(str(col)) if isinstance(col, str) else int(col)
                if not rng[1] <= c <= rng[3]:
                    raise BookError(f"Sort column {col} isn't in {range_text(rng)}.")
                by.append((c, bool(b.get("desc")) if isinstance(b, dict) else False))
            if not by:
                raise BookError("Say which column to sort by.")
            vals = values(data)[sheet["id"]]
            structure.sort_rows(sheet, vals, rng, by, bool(op.get("header")))
        elif kind == "set_filter":  # {"sheet", "range", "criteria"}
            sheet = find_sheet(data, op.get("sheet"))
            sheet["filter"] = filter_spec(
                {"range": op.get("range"), "criteria": op.get("criteria")}
            )
        elif kind == "clear_filter":
            find_sheet(data, op.get("sheet"))["filter"] = None
        elif kind == "freeze":  # {"sheet", "rows", "cols"}
            find_sheet(data, op.get("sheet"))["freeze"] = _freeze(op)
        elif kind == "merge":  # {"sheet", "range"}
            sheet = find_sheet(data, op.get("sheet"))
            rng = _range(op.get("range"))
            if (rng[0], rng[1]) == (rng[2], rng[3]):
                raise BookError("Merge needs more than one cell.")
            current = [parse_range_text(m) for m in sheet["merges"]]
            if any(_overlap(rng, m) for m in current):
                raise BookError("That overlaps merged cells; unmerge them first.")
            if len(current) >= MAX_MERGES:
                raise BookError("Too many merged areas.")
            # Only the top-left cell's content is kept, as in other spreadsheets.
            for r in range(rng[0], rng[2] + 1):
                for c in range(rng[1], rng[3] + 1):
                    if (r, c) != (rng[0], rng[1]):
                        sheet["cells"].pop(addr(r, c), None)
            sheet["merges"].append(range_text(rng))
        elif kind == "unmerge":  # {"sheet", "range"}: every merge touching it
            sheet = find_sheet(data, op.get("sheet"))
            rng = _range(op.get("range"))
            sheet["merges"] = [m for m in sheet["merges"] if not _overlap(parse_range_text(m), rng)]
        elif kind == "add_cf":  # {"sheet", "rule"}
            sheet = find_sheet(data, op.get("sheet"))
            if len(sheet["cf"]) >= MAX_RULES:
                raise BookError(f"A sheet holds at most {MAX_RULES} conditional formats.")
            sheet["cf"].append(cf_rule(op.get("rule")))
        elif kind == "delete_cf":  # {"sheet", "id"}
            sheet = find_sheet(data, op.get("sheet"))
            sheet["cf"] = [r for r in sheet["cf"] if r["id"] != op.get("id")]
        elif kind == "clear_cf":  # {"sheet", "range"?}: rules touching the range, or all
            sheet = find_sheet(data, op.get("sheet"))
            if op.get("range"):
                rng = _range(op["range"])
                sheet["cf"] = [
                    r for r in sheet["cf"] if not _overlap(parse_range_text(r["range"]), rng)
                ]
            else:
                sheet["cf"] = []
        elif kind == "add_chart":  # {"sheet", "chart"}
            sheet = find_sheet(data, op.get("sheet"))
            if len(sheet["charts"]) >= MAX_CHARTS:
                raise BookError(f"A sheet holds at most {MAX_CHARTS} charts.")
            spec = chart_spec(op.get("chart"))
            if any(c["id"] == spec["id"] for c in sheet["charts"]):
                raise BookError("There is already a chart with that id.")
            sheet["charts"].append(spec)
        elif kind == "update_chart":  # {"sheet", "id", "chart": {fields}}
            sheet = find_sheet(data, op.get("sheet"))
            i = next((i for i, c in enumerate(sheet["charts"]) if c["id"] == op.get("id")), None)
            if i is None:
                raise BookError(f"No chart {op.get('id')!r} on this sheet.")
            sheet["charts"][i] = chart_spec(
                {**(op.get("chart") or {}), "id": op["id"]}, sheet["charts"][i]
            )
        elif kind == "delete_chart":  # {"sheet", "id"}
            sheet = find_sheet(data, op.get("sheet"))
            sheet["charts"] = [c for c in sheet["charts"] if c["id"] != op.get("id")]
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


__all__ = ["BookError", "apply", "block", "col_index", "col_name", "ensure", "find_sheet",
           "new_book", "normalize", "range_of", "shown", "text", "used_range", "values"]  # fmt: skip
