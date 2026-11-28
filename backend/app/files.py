"""Import and export: Excel (.xlsx) and CSV."""

import csv
import datetime as dt
import io
import re

from openpyxl import Workbook as XlsxBook
from openpyxl import load_workbook
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule, FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app import book
from app.formulas import Err, date_serial, display, parse_input, parse_ref

IMPORTABLE = (".xlsx", ".csv", ".tsv", ".txt")
NUMBER_FORMATS = {"number": "#,##0.00", "integer": "#,##0", "percent": "0.00%",
                  "currency": '"$"#,##0.00', "date": "yyyy-mm-dd", "text": "@"}  # fmt: skip


def _title(name: str) -> str:
    return re.sub(r"\.[^.]+$", "", name).strip() or "Imported"


def import_file(name: str, data: bytes) -> tuple[str, dict]:
    """(title, workbook data) from an uploaded file. Raises ValueError for what can't be read."""
    lower = name.lower()
    if lower.endswith(".xlsx"):
        return _title(name), _import_xlsx(data)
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


def _import_xlsx(data: bytes) -> dict:
    try:
        wb = load_workbook(io.BytesIO(data), data_only=False)
    except Exception as exc:  # noqa: BLE001 - any parse failure means "not an Excel file"
        raise ValueError("That doesn't look like an Excel workbook (.xlsx).") from exc
    sheets = []
    total = 0
    for ws in wb.worksheets[: book.MAX_SHEETS]:
        cells, styles, widths = {}, {}, {}
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if v is None or v == "":
                    continue
                total += 1
                if total > book.MAX_CELLS:
                    raise ValueError(
                        f"That workbook has more than {book.MAX_CELLS:,} filled cells."
                    )
                a = cell.coordinate
                if isinstance(v, dt.datetime | dt.date):
                    d = v.date() if isinstance(v, dt.datetime) else v
                    cells[a] = d.isoformat()
                elif isinstance(v, bool):
                    cells[a] = "TRUE" if v else "FALSE"
                elif isinstance(v, int | float):
                    cells[a] = f"{v:.15g}"
                else:
                    cells[a] = str(v)
                st = {}
                if cell.font and cell.font.b:
                    st["b"] = True
                if cell.font and cell.font.i:
                    st["i"] = True
                if cell.alignment and cell.alignment.horizontal in book.ALIGNS:
                    st["align"] = cell.alignment.horizontal
                fmt = cell.number_format or ""
                if cell.is_date:
                    st["nf"] = "date"
                elif "%" in fmt:
                    st["nf"] = "percent"
                elif "$" in fmt or "€" in fmt or "£" in fmt:
                    st["nf"] = "currency"
                elif fmt in ("0.00", "#,##0.00"):
                    st["nf"] = "number"
                elif fmt == "#,##0":
                    st["nf"] = "integer"
                if st:
                    styles[a] = st
        for letter, dim in ws.column_dimensions.items():
            if dim.width:
                widths[letter] = int(dim.width * 7 + 5)
        frozen = ws.freeze_panes  # the top-left cell that isn't frozen, like "B2"
        rows = cols = 0
        if frozen and (f := parse_ref(str(frozen))):
            rows, cols = f
        merges = [str(m) for m in ws.merged_cells.ranges]
        sheets.append({"name": ws.title, "cells": cells, "styles": styles, "widths": widths,
                       "merges": merges, "freeze": {"rows": rows, "cols": cols}})  # fmt: skip
    return book.normalize({"sheets": sheets})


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
                nf = sheet["styles"].get(a, {}).get("nf")
                row.append(display(v, "date") if nf == "date" else _plain(v))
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


def export_xlsx(data: dict) -> bytes:
    """An Excel workbook: formulas stay formulas (Excel recalculates them); styles, number
    formats and column widths carry over."""
    wb = XlsxBook()
    wb.remove(wb.active)
    for sheet in data["sheets"]:
        ws = wb.create_sheet(sheet["name"][:31])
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
            if st.get("b") or st.get("i"):
                cell.font = Font(bold=bool(st.get("b")), italic=bool(st.get("i")))
            if st.get("align"):
                cell.alignment = Alignment(horizontal=st["align"])
            if st.get("nf") in NUMBER_FORMATS:
                cell.number_format = NUMBER_FORMATS[st["nf"]]
        for col, px in sheet["widths"].items():
            ws.column_dimensions[col].width = max(4, (px - 5) / 7)
        for m in sheet.get("merges", []):
            if ":" in m:
                ws.merge_cells(m)
        fz = sheet.get("freeze") or {}
        if fz.get("rows") or fz.get("cols"):
            ws.freeze_panes = f"{get_column_letter(fz.get('cols', 0) + 1)}{fz.get('rows', 0) + 1}"
        for rule in sheet.get("cf", []):
            _export_cf(ws, rule)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


__all__ = ["date_serial", "export_csv", "export_xlsx", "import_file"]


def _excel_value(v) -> str:
    if isinstance(v, int | float) and not isinstance(v, bool):
        return f"{v:.15g}"
    return '"' + str(v).replace('"', '""') + '"'


def _export_cf(ws, rule: dict) -> None:
    """A conditional format as Excel's own rule, so it keeps working there."""
    rng = rule["range"]
    st = rule.get("style") or {}
    fill = (
        PatternFill(
            fill_type="solid", start_color=st["bg"][1:].upper(), end_color=st["bg"][1:].upper()
        )
        if st.get("bg")
        else None
    )
    font = Font(
        color=st["color"][1:].upper() if st.get("color") else None, bold=bool(st.get("b")) or None
    )
    kind = rule["type"]
    first = rng.split(":")[0]
    if kind == "color_scale":
        ws.conditional_formatting.add(rng, ColorScaleRule(
            start_type="min", start_color=rule["low"][1:].upper(),
            end_type="max", end_color=rule["high"][1:].upper()))  # fmt: skip
        return
    ops = {"greater": "greaterThan", "less": "lessThan", "equal": "equal", "between": "between"}
    if kind in ops:
        formula = [_excel_value(rule["value"])]
        if kind == "between":
            formula.append(_excel_value(rule["value2"]))
        ws.conditional_formatting.add(
            rng, CellIsRule(operator=ops[kind], formula=formula, fill=fill, font=font)
        )
        return
    formula = {
        "text_contains": f"NOT(ISERROR(SEARCH({_excel_value(rule.get('value', ''))},{first})))",
        "blank": f"LEN(TRIM({first}))=0",
        "not_blank": f"LEN(TRIM({first}))>0",
    }[kind]
    ws.conditional_formatting.add(rng, FormulaRule(formula=[formula], fill=fill, font=font))
