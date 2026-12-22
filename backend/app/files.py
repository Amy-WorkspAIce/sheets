"""Import and export: Excel (.xlsx) and CSV.

Everything a sheet holds goes both ways through .xlsx: values and formulas, bold, italic,
alignment, text and fill colors, borders, number formats (presets and custom patterns),
column widths, merged cells, frozen panes, the filter's range, conditional formats, data
validation and charts. What an imported file has that Sheets can't show is listed in
``notes`` so the person knows what was left out.
"""

import csv
import datetime as dt
import io
import re

from openpyxl import Workbook as XlsxBook
from openpyxl import load_workbook
from openpyxl.chart import AreaChart, BarChart, LineChart, PieChart, Reference, ScatterChart
from openpyxl.chart import Series as XlsxSeries
from openpyxl.chart.data_source import NumDataSource, NumRef, StrRef
from openpyxl.chart.series import SeriesLabel
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule, Rule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.styles.colors import COLOR_INDEX
from openpyxl.styles.differential import DifferentialStyle
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from app import book, numfmt, sheetcharts
from app.formulas import Err, date_serial, display, parse_input, parse_ref, serial_date
from app.structure import parse_range_text, range_text

IMPORTABLE = (".xlsx", ".csv", ".tsv", ".txt")
NUMBER_FORMATS = {"number": "#,##0.00", "integer": "#,##0", "percent": "0.00%",
                  "currency": '"$"#,##0.00', "date": "yyyy-mm-dd", "text": "@"}  # fmt: skip
PRESETS = {v: k for k, v in NUMBER_FORMATS.items()} | {
    "0.00": "number", "0%": "percent", "$#,##0.00": "currency", "yyyy\\-mm\\-dd": "date",
    "mm-dd-yy": "date"}  # fmt: skip
SIDES = {"t": "top", "r": "right", "b": "bottom", "l": "left"}
EXCEL_BORDERS = {"hair": "thin", "mediumDashed": "dashed", "dashDot": "dashed",
                 "mediumDashDot": "dashed", "dashDotDot": "dotted", "mediumDashDotDot": "dotted",
                 "slantDashDot": "dashed"}  # fmt: skip
CELL_IS = {"greater": "greaterThan", "less": "lessThan", "greater_equal": "greaterThanOrEqual",
           "less_equal": "lessThanOrEqual", "equal": "equal", "not_equal": "notEqual",
           "between": "between", "not_between": "notBetween"}  # fmt: skip
DV_TYPES = {"number": "decimal", "whole": "whole", "date": "date", "text_length": "textLength"}
CM_PER_PX = 2.54 / 96
DEFAULT_PX = 100


def _title(name: str) -> str:
    return re.sub(r"\.[^.]+$", "", name).strip() or "Imported"


def import_file(name: str, data: bytes, notes: list[str] | None = None) -> tuple[str, dict]:
    """(title, workbook data) from an uploaded file. Raises ValueError for what can't be read.
    What the file has that Sheets can't show is added to ``notes``."""
    notes = notes if notes is not None else []
    lower = name.lower()
    if lower.endswith(".xlsx"):
        return _title(name), _import_xlsx(data, notes)
    if lower.endswith((".csv", ".tsv", ".txt")):
        return _title(name), _import_csv(
            _title(name), data, "\t" if lower.endswith(".tsv") else None
        )
    raise ValueError(f"Import {', '.join(IMPORTABLE)} files.")


def _import_csv(title: str, data: bytes, delimiter: str | None) -> dict:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(text[:5000], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    cells: dict[str, str] = {}
    for r, row in enumerate(csv.reader(io.StringIO(text), delimiter=delimiter)):
        for c, v in enumerate(row):
            if v != "":
                if len(cells) >= book.MAX_CELLS:
                    raise ValueError(f"That file has more than {book.MAX_CELLS:,} filled cells.")
                cells[f"{get_column_letter(c + 1)}{r + 1}"] = v
    name = re.sub(r"[\[\]:*?/\\']", "", title)[:60] or "Sheet1"
    return book.normalize({"sheets": [{"name": name, "cells": cells}]})


def _rgb(color) -> str | None:
    """A color as #rrggbb, when the file says it plainly (theme colors are left out)."""
    if color is None:
        return None
    try:
        if color.type == "rgb" and isinstance(color.rgb, str) and len(color.rgb) in (6, 8):
            return "#" + color.rgb[-6:].lower()
        if color.type == "indexed" and isinstance(color.indexed, int) and color.indexed < 64:
            return "#" + COLOR_INDEX[color.indexed][-6:].lower()
    except (AttributeError, TypeError, IndexError):
        return None
    return None


def _fill(fill) -> str | None:
    if fill is None or getattr(fill, "fill_type", None) != "solid":
        return None
    return _rgb(fill.fgColor) or _rgb(fill.bgColor)


def _cell_style(cell) -> dict:
    st: dict = {}
    font = cell.font
    if font and font.b:
        st["b"] = True
    if font and font.i:
        st["i"] = True
    if font and (color := _rgb(font.color)) and color != "#000000":
        st["color"] = color
    if cell.fill and (bg := _fill(cell.fill)) and bg != "#ffffff":
        st["bg"] = bg
    if cell.alignment and cell.alignment.horizontal in book.ALIGNS:
        st["align"] = cell.alignment.horizontal
    bd, bdc = {}, None
    if cell.border:
        for short, side in SIDES.items():
            line = getattr(cell.border, side)
            style = EXCEL_BORDERS.get(line.style, line.style) if line else None
            if style in book.BORDERS:
                bd[short] = style
                bdc = bdc or _rgb(line.color)
    if bd:
        st["bd"] = bd
        if bdc and bdc != "#000000":
            st["bdc"] = bdc
    fmt = cell.number_format or "General"
    if fmt in PRESETS:
        st["nf"] = PRESETS[fmt]
    elif fmt.lower() != "general":
        st["nf"], st["fmt"] = "custom", fmt
    return st


def _cell_text(v, fmt: str) -> str:
    if isinstance(v, dt.datetime):
        if v.time() == dt.time(0):
            return v.date().isoformat()
        serial = date_serial(v.date()) + (v.hour * 3600 + v.minute * 60 + v.second) / 86400
        return f"{serial:.10g}"
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, dt.time):
        return f"{(v.hour * 3600 + v.minute * 60 + v.second) / 86400:.10g}"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int | float):
        return f"{v:.15g}"
    return str(v)


def _import_xlsx(data: bytes, notes: list[str]) -> dict:
    try:
        wb = load_workbook(io.BytesIO(data), data_only=False)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("That doesn't look like an Excel workbook (.xlsx).") from exc
    sheets = []
    total = 0
    for ws in wb.worksheets[: book.MAX_SHEETS]:
        cells, styles, widths = {}, {}, {}
        for row in ws.iter_rows():
            for cell in row:
                st = _cell_style(cell)
                a = cell.coordinate
                v = cell.value
                if v is not None and v != "":
                    total += 1
                    if total > book.MAX_CELLS:
                        raise ValueError(
                            f"That workbook has more than {book.MAX_CELLS:,} filled cells."
                        )
                    cells[a] = _cell_text(v, cell.number_format or "")
                    if isinstance(v, dt.date) and "nf" not in st:
                        st["nf"] = "date"
                if st:
                    styles[a] = st
        for letter, dim in ws.column_dimensions.items():
            if dim.width:
                widths[letter] = int(dim.width * 7 + 5)
        frozen = ws.freeze_panes
        rows = cols = 0
        if frozen and (f := parse_ref(str(frozen))):
            rows, cols = f
        merges = [str(m) for m in ws.merged_cells.ranges]
        flt = None
        if ws.auto_filter and ws.auto_filter.ref and parse_range_text(ws.auto_filter.ref):
            flt = {"range": ws.auto_filter.ref, "criteria": {}}
            if ws.auto_filter.filterColumn:
                notes.append(f"{ws.title}: the filter's choices (its range is kept)")
        sheets.append({"name": ws.title, "cells": cells, "styles": styles, "widths": widths,
                       "merges": merges, "freeze": {"rows": rows, "cols": cols}, "filter": flt,
                       "cf": _import_cf(ws, notes), "validation": _import_dv(ws, notes),
                       "charts": _import_charts(ws, notes)})  # fmt: skip
    if len(wb.worksheets) > book.MAX_SHEETS:
        notes.append(f"sheets after the first {book.MAX_SHEETS}")
    if getattr(wb, "chartsheets", None):
        notes.append(f"{len(wb.chartsheets)} chart sheet(s)")
    return book.normalize({"sheets": sheets})


def _formula_value(text):
    """A number or quoted text written in a rule's formula; None for anything else."""
    if text is None:
        return None
    t = str(text).strip()
    if len(t) >= 2 and t[0] == t[-1] == '"':
        return t[1:-1].replace('""', '"')
    v, _ = parse_input(t)
    return v if isinstance(v, int | float) and not isinstance(v, bool) else None


def _dxf_style(dxf) -> dict:
    style: dict = {}
    if dxf is None:
        return style
    if dxf.fill is not None:
        for c in (dxf.fill.bgColor, dxf.fill.fgColor):
            if rgb := _rgb(c):
                style["bg"] = rgb
                break
    if dxf.font is not None:
        if rgb := _rgb(dxf.font.color):
            style["color"] = rgb
        if dxf.font.b:
            style["b"] = True
    return style


SEARCH = re.compile(r'^NOT\(ISERROR\(SEARCH\("((?:[^"]|"")*)",\s*\$?[A-Z]+\$?\d+\)\)\)$', re.I)
BLANK = re.compile(r"^LEN\(TRIM\(\$?[A-Z]+\$?\d+\)\)\s*(=\s*0|>\s*0)$", re.I)


def _cf_from_rule(rule) -> dict | None:
    kind = rule.type
    style = _dxf_style(rule.dxf)
    if kind == "cellIs":
        op = next((k for k, v in CELL_IS.items() if v == rule.operator), None)
        vals = [_formula_value(f) for f in (rule.formula or [])]
        if op is None or not vals or vals[0] is None:
            return None
        out = {"type": op, "value": vals[0], "style": style}
        if op in ("between", "not_between"):
            if len(vals) < 2 or vals[1] is None:
                return None
            out["value2"] = vals[1]
        return out
    if kind == "containsText" and rule.text:
        return {"type": "text_contains", "value": rule.text, "style": style}
    if kind == "containsBlanks":
        return {"type": "blank", "style": style}
    if kind == "notContainsBlanks":
        return {"type": "not_blank", "style": style}
    if kind == "colorScale" and rule.colorScale is not None:
        colors = [c for c in (_rgb(x) for x in rule.colorScale.color) if c]
        if len(colors) >= 2:
            return {"type": "color_scale", "low": colors[0], "high": colors[-1]}
        return None
    if kind == "expression" and rule.formula:
        f = str(rule.formula[0]).strip()
        if m := SEARCH.match(f):
            return {"type": "text_contains", "value": m[1].replace('""', '"'), "style": style}
        if m := BLANK.match(f):
            return {"type": "blank" if m[1].startswith("=") else "not_blank", "style": style}
    return None


def _parts(sqref) -> list[str]:
    return [p if ":" in p else f"{p}:{p}" for p in str(sqref).split()]


def _import_cf(ws, notes: list[str]) -> list[dict]:
    """Conditional formats Sheets has a kind for; the others are counted in ``notes``."""
    out, left = [], 0
    found = [(rule, cf.sqref) for cf in ws.conditional_formatting for rule in cf.rules]
    found.sort(key=lambda f: -(f[0].priority or 0))
    for rule, sqref in found:
        spec = _cf_from_rule(rule)
        if spec is None:
            left += 1
            continue
        for rng in _parts(sqref):
            try:
                out.append(book.cf_rule({**spec, "range": rng}))
            except book.BookError:
                left += 1
    if left:
        notes.append(f"{ws.title}: {left} conditional format(s) of a kind Sheets doesn't have")
    return out[: book.MAX_RULES]


def _dv_value(kind: str, f):
    v = _formula_value(f)
    if v is None:
        return None
    if kind == "date" and isinstance(v, int | float):
        return serial_date(v).isoformat()
    return v


def _import_dv(ws, notes: list[str]) -> list[dict]:
    out, left = [], 0
    for dv in ws.data_validations.dataValidation:
        spec: dict | None = None
        if dv.type == "list" and dv.formula1:
            f = str(dv.formula1).strip()
            if f.startswith('"'):
                spec = {"type": "list", "items": f.strip('"').split(",")}
            else:
                spec = {"type": "list", "source": f}
        elif dv.type in DV_TYPES.values():
            kind = next(k for k, v in DV_TYPES.items() if v == dv.type)
            op = next((k for k, v in CELL_IS.items() if v == (dv.operator or "between")), None)
            v1, v2 = _dv_value(kind, dv.formula1), _dv_value(kind, dv.formula2)
            if op and v1 is not None and (op not in ("between", "not_between") or v2 is not None):
                spec = {"type": kind, "op": op, "value": v1, "value2": v2}
        if spec is None:
            left += 1
            continue
        spec["reject"] = dv.errorStyle in (None, "stop") and bool(dv.showErrorMessage)
        if dv.error:
            spec["message"] = dv.error
        for rng in _parts(dv.sqref):
            try:
                out.append(book.dv_rule({**spec, "range": rng}))
            except book.BookError:
                left += 1
    if left:
        notes.append(f"{ws.title}: {left} validation rule(s) Sheets can't check (formulas, times)")
    return out[: book.MAX_RULES]


def _ref_box(f) -> tuple[str, tuple[int, int, int, int]] | None:
    if not f:
        return None
    m = re.match(r"^(?:'((?:[^']|'')+)'|([^!]+))!(.+)$", str(f).strip())
    if not m:
        return None
    rng = m[3].replace("$", "")
    box = parse_range_text(rng if ":" in rng else f"{rng}:{rng}")
    if box is None:
        return None
    return (m[1].replace("''", "'") if m[1] else m[2]), box


def _chart_kind(ch) -> str | None:
    name = type(ch).__name__
    if name == "BarChart":
        if ch.grouping in ("stacked", "percentStacked"):
            return "stacked_bar"
        return "horizontal_bar" if ch.type == "bar" else "bar"
    return {"LineChart": "line", "AreaChart": "area", "PieChart": "pie",
            "ScatterChart": "scatter"}.get(name)  # fmt: skip


def _chart_title(ch) -> str:
    try:
        return "".join(r.t for p in ch.title.tx.rich.p for r in (p.r or []) if r.t)
    except AttributeError:
        return ""


EMU_PER_PX = 9525


def _chart_size(ch) -> tuple[int, int]:
    """A chart's size in pixels, from where the file places it (one corner and a size, or two
    corners counted in default column widths and row heights)."""
    anchor = getattr(ch, "anchor", None)
    ext = getattr(anchor, "ext", None)
    if ext is not None and ext.width and ext.height:
        return int(ext.width / EMU_PER_PX), int(ext.height / EMU_PER_PX)
    frm, to = getattr(anchor, "_from", None), getattr(anchor, "to", None)
    if frm is not None and to is not None:
        w = (to.col - frm.col) * 64 + (to.colOff - frm.colOff) / EMU_PER_PX
        h = (to.row - frm.row) * 20 + (to.rowOff - frm.rowOff) / EMU_PER_PX
        return int(w), int(h)
    return 520, 320


def _import_charts(ws, notes: list[str]) -> list[dict]:
    out, left = [], 0
    for ch in getattr(ws, "_charts", []):
        kind = _chart_kind(ch)
        boxes, names, vals = [], False, []
        for s in ch.series:
            val = s.yVal if kind == "scatter" else s.val
            cat = s.xVal if kind == "scatter" else s.cat
            b = _ref_box(val.numRef.f) if val is not None and val.numRef is not None else None
            if b is None:
                continue
            vals.append(b[1])
            boxes.append(b)
            if s.tx is not None and s.tx.strRef is not None and (t := _ref_box(s.tx.strRef.f)):
                boxes.append(t)
                names = True
            ref = (cat.numRef or cat.strRef) if cat is not None else None
            if ref is not None and (c := _ref_box(ref.f)):
                boxes.append(c)
        if not kind or not boxes or any(b[0] != ws.title for b in boxes):
            left += 1
            continue
        box = (min(b[1][0] for b in boxes), min(b[1][1] for b in boxes),
               max(b[1][2] for b in boxes), max(b[1][3] for b in boxes))  # fmt: skip
        by_rows = all(v[0] == v[2] for v in vals) and any(v[1] != v[3] for v in vals)
        frm = getattr(getattr(ch, "anchor", None), "_from", None)
        anchor = f"{get_column_letter(frm.col + 1)}{frm.row + 1}" if frm is not None else "A1"
        width, height = _chart_size(ch)
        try:
            out.append(book.chart_spec({
                "type": kind, "range": range_text(box), "title": _chart_title(ch),
                "anchor": anchor, "series_in": "rows" if by_rows else "columns",
                "header": names, "width": width, "height": height}))  # fmt: skip
        except book.BookError:
            left += 1
    if left:
        notes.append(f"{ws.title}: {left} chart(s) of a kind or layout Sheets doesn't have")
    return out[: book.MAX_CHARTS]


def export_csv(data: dict, sheet_ref: str | None) -> str:
    sheet = book.find_sheet(data, sheet_ref)
    vals = book.values(data)[sheet["id"]]
    rng = book.used_range(sheet)
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    if rng:
        top, left, bottom, right = rng
        for r in range(0, bottom + 1):
            row = []
            for c in range(0, right + 1):
                a = f"{get_column_letter(c + 1)}{r + 1}"
                v = vals.get(a)
                st = sheet["styles"].get(a, {})
                dated = st.get("nf") == "date" or (
                    st.get("nf") == "custom" and numfmt.is_date(st.get("fmt", ""))
                )
                row.append(display(v, "date") if dated else _plain(v))
            w.writerow(row)
    return out.getvalue()


def _plain(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return f"{v:.15g}"
    return str(v)


def _hex(c: str) -> str:
    return "FF" + c[1:].upper()


def _export_style(cell, st: dict) -> None:
    if st.get("b") or st.get("i") or st.get("color"):
        cell.font = Font(bold=bool(st.get("b")), italic=bool(st.get("i")),
                         color=_hex(st["color"]) if st.get("color") else None)  # fmt: skip
    if st.get("bg"):
        cell.fill = PatternFill(fill_type="solid", start_color=_hex(st["bg"]),
                                end_color=_hex(st["bg"]))  # fmt: skip
    if st.get("align"):
        cell.alignment = Alignment(horizontal=st["align"])
    if st.get("nf") == "custom" and st.get("fmt"):
        cell.number_format = st["fmt"]
    elif st.get("nf") in NUMBER_FORMATS:
        cell.number_format = NUMBER_FORMATS[st["nf"]]
    if st.get("bd"):
        color = _hex(st.get("bdc") or "#000000")
        cell.border = Border(**{side: Side(style=st["bd"][short], color=color)
                                for short, side in SIDES.items() if short in st["bd"]})  # fmt: skip


def export_xlsx(data: dict) -> bytes:
    """An Excel workbook: formulas stay formulas (Excel recalculates them) and everything
    else a sheet holds carries over as Excel's own (see the module's docstring)."""
    wb = XlsxBook()
    wb.remove(wb.active)
    values = book.values(data)
    for sheet in data["sheets"]:
        ws = wb.create_sheet(sheet["name"][:31])
        ws.sheet_format.defaultColWidth = (DEFAULT_PX - 5) / 7
        for a, raw in sheet["cells"].items():
            p = parse_ref(a)
            if p is None:
                continue
            cell = ws.cell(row=p[0] + 1, column=p[1] + 1)
            st = sheet["styles"].get(a, {})
            if raw.startswith("=") and len(raw) > 1:
                cell.value = raw
            elif st.get("nf") == "text":
                cell.value = raw
            else:
                v, _ = parse_input(raw)
                if isinstance(v, Err):
                    v = str(v)
                elif st.get("nf") == "date" and isinstance(v, int | float):
                    v = dt.date(1899, 12, 30) + dt.timedelta(days=int(v))
                cell.value = v
        for a, st in sheet["styles"].items():
            if p := parse_ref(a):
                _export_style(ws.cell(row=p[0] + 1, column=p[1] + 1), st)
        for col, px in sheet["widths"].items():
            ws.column_dimensions[col].width = max(4, (px - 5) / 7)
        for m in sheet.get("merges", []):
            if ":" in m:
                ws.merge_cells(m)
        fz = sheet.get("freeze") or {}
        if fz.get("rows") or fz.get("cols"):
            ws.freeze_panes = f"{get_column_letter(fz.get('cols', 0) + 1)}{fz.get('rows', 0) + 1}"
        if sheet.get("filter"):
            ws.auto_filter.ref = sheet["filter"]["range"]
        rules = sheet.get("cf", [])
        for i, rule in enumerate(rules):
            _export_cf(ws, rule, len(rules) - i)
        for rule in sheet.get("validation", []):
            _export_dv(ws, rule)
        for spec in sheet.get("charts", []):
            _export_chart(ws, spec, values[sheet["id"]])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


__all__ = ["date_serial", "export_csv", "export_xlsx", "import_file"]


def _excel_value(v) -> str:
    if isinstance(v, int | float) and not isinstance(v, bool):
        return f"{v:.15g}"
    return '"' + str(v).replace('"', '""') + '"'


def _export_cf(ws, rule: dict, priority: int) -> None:
    """A conditional format as Excel's own rule, so it keeps working there. In Sheets later
    rules win and in Excel the lowest priority number does, so later rules get lower numbers."""
    rng = rule["range"]
    st = rule.get("style") or {}
    fill = (
        PatternFill(fill_type="solid", start_color=_hex(st["bg"]), end_color=_hex(st["bg"]))
        if st.get("bg")
        else None
    )
    font = Font(
        color=_hex(st["color"]) if st.get("color") else None, bold=bool(st.get("b")) or None
    )
    kind = rule["type"]
    first = rng.split(":")[0]
    if kind == "color_scale":
        scale = ColorScaleRule(start_type="min", start_color=_hex(rule["low"]),
                               end_type="max", end_color=_hex(rule["high"]))  # fmt: skip
        scale.priority = priority
        ws.conditional_formatting.add(rng, scale)
        return
    if kind in CELL_IS:
        formula = [_excel_value(rule["value"])]
        if kind in ("between", "not_between"):
            formula.append(_excel_value(rule["value2"]))
        cell_is = CellIsRule(operator=CELL_IS[kind], formula=formula, fill=fill, font=font)
        cell_is.priority = priority
        ws.conditional_formatting.add(rng, cell_is)
        return
    dxf = DifferentialStyle(font=font, fill=fill)
    if kind == "text_contains":
        text = str(rule.get("value", ""))
        r = Rule(type="containsText", operator="containsText", text=text, dxf=dxf,
                 formula=[f"NOT(ISERROR(SEARCH({_excel_value(text)},{first})))"])  # fmt: skip
    elif kind == "blank":
        r = Rule(type="containsBlanks", dxf=dxf, formula=[f"LEN(TRIM({first}))=0"])
    else:
        r = Rule(type="notContainsBlanks", dxf=dxf, formula=[f"LEN(TRIM({first}))>0"])
    r.priority = priority
    ws.conditional_formatting.add(rng, r)


def _dv_formula(kind: str, v) -> str:
    if kind == "date":
        n, _ = parse_input(str(v))
        return f"{n:.15g}" if isinstance(n, int | float) else "0"
    return f"{v:.15g}" if isinstance(v, int | float) else str(v)


def _quoted(name: str) -> str:
    if re.fullmatch(r"[A-Za-z_][\w.]*", name):
        return name
    return "'" + name.replace("'", "''") + "'"


def _abs_range(box: tuple[int, int, int, int]) -> str:
    t, left, b, r = box
    return f"${get_column_letter(left + 1)}${t + 1}:${get_column_letter(r + 1)}${b + 1}"


def _export_dv(ws, rule: dict) -> None:
    kind = rule["type"]
    kw: dict = {"allow_blank": True, "showErrorMessage": True,
                "errorStyle": "stop" if rule.get("reject", True) else "warning"}  # fmt: skip
    if rule.get("message"):
        kw["error"] = rule["message"]
    if kind == "list":
        if "source" in rule:
            name, _, rng = rule["source"].rpartition("!")
            box = parse_range_text(rng)
            ref = _abs_range(box) if box else rng
            if name and not name.startswith("'"):
                name = _quoted(name)
            formula = f"{name}!{ref}" if name else ref
        else:
            items, length = [], 0
            for i in rule.get("items", []):
                clean = i.replace(",", " ").replace('"', "'")
                if length + len(clean) + 1 > 250:
                    break
                items.append(clean)
                length += len(clean) + 1
            formula = '"' + ",".join(items) + '"'
        dv = DataValidation(type="list", formula1=formula, **kw)
    else:
        second = rule.get("value2")
        dv = DataValidation(
            type=DV_TYPES[kind], operator=CELL_IS[rule["op"]],
            formula1=_dv_formula(kind, rule["value"]),
            formula2=_dv_formula(kind, second) if second is not None else None, **kw)  # fmt: skip
    dv.add(rule["range"])
    ws.add_data_validation(dv)


def _export_chart(ws, spec: dict, values: dict) -> None:
    """A chart as Excel's own, reading the same cells (so it follows the data there too).
    The layout is the one Sheets draws: see app.sheetcharts.data."""
    rng = parse_range_text(spec["range"])
    if rng is None:
        return
    labels, series = sheetcharts.data(spec, values)
    if not series:
        return
    t, lft, b, r = rng
    rows = spec.get("series_in") == "rows"
    length = (r - lft + 1) if rows else (b - t + 1)
    width = (b - t + 1) if rows else (r - lft + 1)
    header = int(bool(spec.get("header", True)) and length > 1)
    has_labels = int(width > 1 and len(series) == width - 1)
    kind = spec["type"]
    chart = {"bar": BarChart, "horizontal_bar": BarChart, "stacked_bar": BarChart,
             "line": LineChart, "area": AreaChart, "pie": PieChart,
             "scatter": ScatterChart}[kind]()  # fmt: skip
    if kind == "horizontal_bar":
        chart.type = "bar"
    if kind == "stacked_bar":
        chart.grouping, chart.overlap = "stacked", 100
    if rows:
        cat = Reference(ws, min_col=lft + 1 + header, max_col=r + 1, min_row=t + 1, max_row=t + 1)
        refs = [(Reference(ws, min_col=lft + 1 + header, max_col=r + 1, min_row=row, max_row=row),
                 (row - 1, lft))
                for row in range(t + 1 + has_labels, b + 2)]  # fmt: skip
    else:
        cat = Reference(ws, min_col=lft + 1, min_row=t + 1 + header, max_row=b + 1)
        refs = [(Reference(ws, min_col=col, min_row=t + 1 + header, max_row=b + 1),
                 (t, col - 1))
                for col in range(lft + 1 + has_labels, r + 2)]  # fmt: skip
    if kind == "pie":
        refs = refs[:1]
    for vals, (nr, nc) in refs:
        if kind == "scatter":
            s = XlsxSeries(vals, cat if has_labels else None)
            if s.yVal is None:
                s.yVal, s.val = NumDataSource(numRef=NumRef(f=str(vals))), None
            chart.series.append(s)
        else:
            chart.add_data(vals, titles_from_data=False, from_rows=rows)
        if header:
            name = f"{_quoted(ws.title)}!${get_column_letter(nc + 1)}${nr + 1}"
            chart.series[-1].tx = SeriesLabel(strRef=StrRef(f=name))
    if has_labels and kind != "scatter":
        chart.set_categories(cat)
    if kind != "pie":
        chart.varyColors = False
        chart.x_axis.delete = False
        chart.y_axis.delete = False
    for s in chart.series:
        if kind in ("line", "scatter"):
            s.smooth = False
    if kind == "scatter":
        chart.style = 13
        for s in chart.series:
            s.marker.symbol = "circle"
            s.graphicalProperties.line.noFill = True
    if spec.get("title"):
        chart.title = spec["title"]
    chart.width = spec.get("width", 520) * CM_PER_PX
    chart.height = spec.get("height", 320) * CM_PER_PX
    ws.add_chart(chart, spec.get("anchor") or "A1")
