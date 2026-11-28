"""Changes to a sheet's shape: inserting and deleting rows and columns (with every formula
that points at them rewritten), sorting, and the sheet's extras that sit on ranges (merged
cells, conditional formats, charts, the filter).

References are rewritten the way other spreadsheets do it:

- Inserting before a row/column pushes every reference at or after it along, relative and
  ``$absolute`` alike; a range that spans the insert point grows.
- Deleting shrinks a range that loses some of its rows/columns, and turns a reference (or a
  range) that loses all of them into ``#REF!``.
- Sorting moves whole rows; a moved formula's relative references move with it (``=B5*2``
  moved to row 2 reads ``=B2*2``), like a cut and paste.
"""

import re
from collections.abc import Callable

from app.formulas import addr, col_index, col_name, parse_input, parse_ref

# A cell or range reference, optionally on another sheet. Text in quotes is skipped by the
# caller; the lookarounds keep function names (LOG10) and sheet names from matching.
REF = re.compile(
    r"(?<![\w.$'!:])(?P<sheet>(?:'(?:[^']|'')+'|[A-Za-z_][\w.]*)!)?"
    r"(?P<a>\$?[A-Za-z]{1,2}\$?\d{1,7})(?::(?P<b>\$?[A-Za-z]{1,2}\$?\d{1,7}))?(?![\w(!])"
)
PART = re.compile(r"^(\$?)([A-Za-z]{1,2})(\$?)(\d+)$")
STRING = re.compile(r'("(?:[^"]|"")*")')

Range = tuple[int, int, int, int]  # top, left, bottom, right (0-based, inclusive)


def _sheet_of(prefix: str | None) -> str | None:
    if not prefix:
        return None
    name = prefix[:-1]
    if name.startswith("'"):
        name = name[1:-1].replace("''", "'")
    return name


def _parts(ref: str) -> tuple[str, int, str, int]:
    m = PART.match(ref)
    assert m
    return m[1], col_index(m[2]), m[3], int(m[4]) - 1


def _fmt(dc: str, c: int, dr: str, r: int) -> str:
    return f"{dc}{col_name(c)}{dr}{r + 1}"


def map_refs(formula: str, fn: Callable[[str | None, str, str | None], str | None]) -> str:
    """Rewrite each reference in a formula (outside strings). ``fn(sheet, a, b)`` gets the
    sheet it names (None: the formula's own) and the cell or range ends, and returns the new
    text without the sheet prefix, or None to keep it."""
    if not formula.startswith("="):
        return formula

    def one(m: re.Match) -> str:
        new = fn(_sheet_of(m["sheet"]), m["a"], m["b"])
        if new is None:
            return m[0]
        if new.startswith("#"):
            return new
        return (m["sheet"] or "") + new

    pieces = STRING.split(formula)
    return "".join(p if i % 2 else REF.sub(one, p) for i, p in enumerate(pieces))


# ---- insert / delete ----


def shift_index(i: int, at: int, count: int, delete: bool) -> int | None:
    """Where index ``i`` goes; None if it was deleted."""
    if not delete:
        return i + count if i >= at else i
    if at <= i < at + count:
        return None
    return i - count if i >= at + count else i


def shift_span(lo: int, hi: int, at: int, count: int, delete: bool) -> tuple[int, int] | None:
    """Where the span [lo, hi] goes; None if every index in it was deleted."""
    if not delete:
        return (lo + count if lo >= at else lo), (hi + count if hi >= at else hi)
    end = at + count - 1
    if lo >= at and hi <= end:
        return None
    new_lo = lo if lo < at else (at if lo <= end else lo - count)
    new_hi = hi if hi < at else (at - 1 if hi <= end else hi - count)
    return new_lo, new_hi


def shift_range(rng: Range, axis: str, at: int, count: int, delete: bool) -> Range | None:
    top, left, bottom, right = rng
    if axis == "rows":
        span = shift_span(top, bottom, at, count, delete)
        return None if span is None else (span[0], left, span[1], right)
    span = shift_span(left, right, at, count, delete)
    return None if span is None else (top, span[0], bottom, span[1])


def range_text(rng: Range) -> str:
    a, b = addr(rng[0], rng[1]), addr(rng[2], rng[3])
    return a if a == b else f"{a}:{b}"


def parse_range_text(text: str) -> Range | None:
    parts = str(text or "").strip().upper().replace("$", "").split(":")
    ends = [parse_ref(p) for p in parts]
    if not 1 <= len(parts) <= 2 or any(e is None for e in ends):
        return None
    a, b = ends[0], ends[-1]
    return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])


def rewrite_for_shift(formula: str, own_sheet: str, target: str, axis: str, at: int, count: int,
                      delete: bool) -> str:  # fmt: skip
    """A formula after rows/columns were inserted into or deleted from sheet ``target``."""
    t = target.lower()

    def fn(sheet: str | None, a: str, b: str | None) -> str | None:
        if (sheet or own_sheet).lower() != t:
            return None
        da, ca, dra, ra = _parts(a)
        if b is None:
            i = ra if axis == "rows" else ca
            j = shift_index(i, at, count, delete)
            if j is None:
                return "#REF!"
            return _fmt(da, ca, dra, j) if axis == "rows" else _fmt(da, j, dra, ra)
        db, cb, drb, rb = _parts(b)
        lo, hi = (ra, rb) if axis == "rows" else (ca, cb)
        flipped = lo > hi
        if flipped:
            lo, hi = hi, lo
        span = shift_span(lo, hi, at, count, delete)
        if span is None:
            return "#REF!"
        nlo, nhi = (span[1], span[0]) if flipped else span
        if axis == "rows":
            return f"{_fmt(da, ca, dra, nlo)}:{_fmt(db, cb, drb, nhi)}"
        return f"{_fmt(da, nlo, dra, ra)}:{_fmt(db, nhi, drb, rb)}"

    return map_refs(formula, fn)


def shift_formula(formula: str, dr: int, dc: int) -> str:
    """A formula moved by (dr, dc): relative references move with it, $ ones stay."""
    if not (dr or dc):
        return formula

    def move(ref: str) -> str:
        d_c, c, d_r, r = _parts(ref)
        c2 = c if d_c else c + dc
        r2 = r if d_r else r + dr
        if c2 < 0 or r2 < 0:
            raise ValueError
        return _fmt(d_c, c2, d_r, r2)

    def fn(_sheet: str | None, a: str, b: str | None) -> str | None:
        try:
            return move(a) + (f":{move(b)}" if b else "")
        except ValueError:
            return "#REF!"

    return map_refs(formula, fn)


def _shift_cells(cells: dict, axis: str, at: int, count: int, delete: bool) -> dict:
    out = {}
    for a, v in cells.items():
        p = parse_ref(a)
        if p is None:
            continue
        r, c = p
        i = shift_index(r if axis == "rows" else c, at, count, delete)
        if i is None:
            continue
        out[addr(i, c) if axis == "rows" else addr(r, i)] = v
    return out


def shift_sheet(data: dict, sheet: dict, axis: str, at: int, count: int, delete: bool) -> None:
    """Insert or delete ``count`` rows/columns at index ``at`` of ``sheet``, in place."""
    sheet["cells"] = _shift_cells(sheet["cells"], axis, at, count, delete)
    sheet["styles"] = _shift_cells(sheet["styles"], axis, at, count, delete)
    if axis == "cols":
        widths = {}
        for letter, w in sheet["widths"].items():
            i = shift_index(col_index(letter), at, count, delete)
            if i is not None:
                widths[col_name(i)] = w
        sheet["widths"] = widths
    for s in data["sheets"]:
        for a, v in list(s["cells"].items()):
            if v.startswith("="):
                s["cells"][a] = rewrite_for_shift(
                    v, s["name"], sheet["name"], axis, at, count, delete
                )
    # Extras that sit on ranges move (or go, when their range is deleted).
    sheet["merges"] = [range_text(r) for m in sheet.get("merges", [])
                       if (r := shift_range(parse_range_text(m), axis, at, count, delete))]  # fmt: skip
    keep = []
    for rule in sheet.get("cf", []):
        r = shift_range(parse_range_text(rule["range"]), axis, at, count, delete)
        if r:
            keep.append({**rule, "range": range_text(r)})
    sheet["cf"] = keep
    charts = []
    for ch in sheet.get("charts", []):
        r = shift_range(parse_range_text(ch["range"]), axis, at, count, delete)
        if r is None:
            continue
        ar, ac = parse_ref(ch["anchor"]) or (0, 0)
        i = ar if axis == "rows" else ac
        j = shift_index(i, at, count, delete)
        j = at if j is None else j  # its anchor row/column went: it sits where they were
        ar, ac = (j, ac) if axis == "rows" else (ar, j)
        charts.append({**ch, "range": range_text(r), "anchor": addr(ar, ac)})
    sheet["charts"] = charts
    flt = sheet.get("filter")
    if flt:
        r = shift_range(parse_range_text(flt["range"]), axis, at, count, delete)
        if r is None:
            sheet["filter"] = None
        else:
            crit = {}
            for letter, c in flt.get("criteria", {}).items():
                i = col_index(letter)
                j = shift_index(i, at, count, delete) if axis == "cols" else i
                if j is not None:
                    crit[col_name(j)] = c
            sheet["filter"] = {"range": range_text(r), "criteria": crit}
    size = "rows" if axis == "rows" else "cols"
    sheet[size] = max(1, sheet[size] + (-count if delete else count))


# ---- sort ----


def _sort_key(v):
    """Numbers first (ascending), then text (case-insensitive), then booleans; blanks last."""
    if v is None or v == "":
        return (3, 0)
    if isinstance(v, bool):
        return (2, int(v))
    if isinstance(v, int | float):
        return (0, v)
    return (1, str(v).lower())


def sort_rows(
    sheet: dict, values: dict, rng: Range, by: list[tuple[int, bool]], header: bool
) -> None:
    """Sort the rows of ``rng`` by columns (index, descending), moving each row's cells and
    styles; formulas in moved rows shift like a cut and paste. Blanks stay last."""
    top, left, bottom, right = rng
    if header:
        top += 1
    if top >= bottom:
        return
    rows = list(range(top, bottom + 1))
    order = rows[:]
    # One stable sort per key, last key first; blanks always go last.
    for c, desc in reversed(by):
        filled = [r for r in order if values.get(addr(r, c)) not in (None, "")]
        blank = [r for r in order if values.get(addr(r, c)) in (None, "")]
        filled.sort(key=lambda r, c=c: _sort_key(values.get(addr(r, c))), reverse=desc)
        order = filled + blank
    old_cells, old_styles = dict(sheet["cells"]), dict(sheet["styles"])
    for new_r, old_r in zip(rows, order, strict=True):
        for c in range(left, right + 1):
            src, dst = addr(old_r, c), addr(new_r, c)
            sheet["cells"].pop(dst, None)
            sheet["styles"].pop(dst, None)
        for c in range(left, right + 1):
            src, dst = addr(old_r, c), addr(new_r, c)
            if src in old_cells:
                v = old_cells[src]
                sheet["cells"][dst] = shift_formula(v, new_r - old_r, 0) if v.startswith("=") else v
            if src in old_styles:
                sheet["styles"][dst] = old_styles[src]


# ---- filters and conditional formats ----

OPS = (">", "<", ">=", "<=", "=", "<>")


def _cmp(v, op: str, target) -> bool:
    if isinstance(target, int | float) and not isinstance(target, bool):
        if not isinstance(v, int | float) or isinstance(v, bool):
            return op == "<>"
        a, b = float(v), float(target)
    else:
        a, b = str("" if v is None else v).lower(), str(target).lower()
    return {">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b, "=": a == b, "<>": a != b}[op]


def shown_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return f"{v:.10g}"
    return str(v)


def row_passes(values: dict, r: int, criteria: dict) -> bool:
    """Whether row ``r`` passes a filter's criteria (all columns must pass)."""
    for letter, c in criteria.items():
        v = values.get(f"{letter}{r + 1}")
        text = shown_text(v)
        if c.get("values") is not None and text not in c["values"]:
            return False
        if c.get("contains") and c["contains"].lower() not in text.lower():
            return False
        if c.get("op") in OPS and not _cmp(v, c["op"], c.get("value")):
            return False
    return True


def hidden_rows(sheet: dict, values: dict) -> list[int]:
    """Rows a sheet's filter hides (0-based), for read_sheet to mention."""
    flt = sheet.get("filter")
    rng = parse_range_text(flt["range"]) if flt else None
    if not rng or not flt.get("criteria"):
        return []
    return [r for r in range(rng[0] + 1, rng[2] + 1) if not row_passes(values, r, flt["criteria"])]


def criterion_value(raw):
    """A filter or rule value as typed ("10", "5%") becomes a number when it is one."""
    if isinstance(raw, int | float) and not isinstance(raw, bool):
        return raw
    v, _ = parse_input(str(raw if raw is not None else ""))
    return v if isinstance(v, int | float) and not isinstance(v, bool) else str(raw or "")
