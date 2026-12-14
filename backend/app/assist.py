"""AI inside the grid, through the AI Platform: ask about the data, explain a formula, and
fill a column from an instruction.

There is deliberately no ``=AI()`` formula: formulas recalculate on every change, and a model
answers differently each time (and slowly), so the sheet would never be stable. Filling a
column writes plain values the user previews and accepts; ask again to refresh them.
"""

import json
import re

from amy_common.ai import AIClient, AIError

from app import book
from app.db import Database
from app.formulas import Err, addr, col_name
from app.structure import parse_range_text

MAX_TABLE_CELLS = 1500
MAX_FILL_ROWS = 200

SYSTEM = (
    "You help someone with a spreadsheet. Cells are addressed like B7 (column letter, row "
    "number). Be brief and concrete; use the actual numbers. Formulas use Excel syntax."
)


async def model(ai: AIClient, db: Database) -> str:
    chosen = db.setting("ai_model")
    if chosen:
        return chosen
    models = await ai.chat_models()
    if not models:
        raise AIError("The AI Platform has no chat model yet. Install one there, then try again.")
    return models[0].id


def table(sheet: dict, values: dict, rng: tuple[int, int, int, int] | None) -> str:
    """Part of a sheet as a Markdown table with column letters and row numbers."""
    if rng is None:
        return "(the sheet is empty)"
    top, left, bottom, right = rng
    width = right - left + 1
    bottom = min(bottom, top + max(1, MAX_TABLE_CELLS // width) - 1)
    lines = ["| | " + " | ".join(col_name(c) for c in range(left, right + 1)) + " |",
             "|---" * (width + 1) + "|"]  # fmt: skip
    for r in range(top, bottom + 1):
        cells = []
        for c in range(left, right + 1):
            a = addr(r, c)
            shown = book.shown(values.get(a), sheet["styles"].get(a)).replace("|", "\\|")
            raw = sheet["cells"].get(a, "")
            cells.append(f"{shown} ({raw})" if raw.startswith("=") else shown)
        lines.append(f"| {r + 1} | " + " | ".join(cells) + " |")
    if bottom < rng[2]:
        lines.append(f"(… rows {bottom + 2}-{rng[2] + 1} left out)")
    return "\n".join(lines)


async def ask(
    ai: AIClient, db: Database, wb: dict, sheet: dict, rng_text: str | None, question: str
) -> str:
    values = book.values(wb["data"])[sheet["id"]]
    rng = parse_range_text(rng_text) if rng_text else None
    used = book.used_range(sheet)
    context = f'Sheet "{sheet["name"]}" of workbook "{wb["title"]}".\n\n'
    if rng and (rng[0], rng[1]) != (rng[2], rng[3]):
        context += f"The selection ({rng_text}):\n{table(sheet, values, rng)}\n\n"
    context += f"The whole sheet:\n{table(sheet, values, used)}"
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"{context}\n\nQuestion: {question}"}]  # fmt: skip
    return (await ai.complete(await model(ai, db), messages, max_tokens=800)).strip()


async def explain(ai: AIClient, db: Database, wb: dict, sheet: dict, cell: str) -> str:
    raw = sheet["cells"].get(cell.upper(), "")
    if not raw.startswith("="):
        raise AIError(f"{cell.upper()} doesn't hold a formula.")
    values = book.values(wb["data"])[sheet["id"]]
    value = book.shown(values.get(cell.upper()), sheet["styles"].get(cell.upper()))
    prompt = (
        f"Explain the formula in {cell.upper()}: {raw}\nIt currently shows: {value}\n\n"
        "In two to five short sentences: what it calculates, using the cells it refers to by "
        "what they hold. If it shows an error, say why and how to fix it.\n\n"
        f"The sheet:\n{table(sheet, values, book.used_range(sheet))}"
    )
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]
    return (await ai.complete(await model(ai, db), messages, max_tokens=500)).strip()


async def fill(ai: AIClient, db: Database, wb: dict, sheet: dict, rng_text: str,
               instruction: str) -> dict[str, str]:  # fmt: skip
    """Values for the cells of a one-column range, one per row, from the rest of each row."""
    rng = parse_range_text(rng_text)
    if rng is None or rng[1] != rng[3]:
        raise AIError("Select cells in one column to fill.")
    top, col, bottom, _ = rng
    if bottom - top + 1 > MAX_FILL_ROWS:
        raise AIError(f"Fill at most {MAX_FILL_ROWS} rows at a time.")
    values = book.values(wb["data"])[sheet["id"]]
    used = book.used_range(sheet) or rng
    header_row = used[0] if used[0] < top else None
    cols = [c for c in range(used[1], used[3] + 1) if c != col]

    def name(c: int) -> str:
        if header_row is not None:
            h = book.shown(values.get(addr(header_row, c)), None)
            if h:
                return h
        return col_name(c)

    rows = []
    for r in range(top, bottom + 1):
        rows.append({name(c): book.shown(values.get(addr(r, c)), sheet["styles"].get(addr(r, c)))
                     for c in cols if not isinstance(values.get(addr(r, c)), Err)})  # fmt: skip
    target = name(col) if header_row is not None else f"column {col_name(col)}"
    prompt = (
        f"Fill in {target} for each of these {len(rows)} rows. Instruction: {instruction}\n\n"
        f"Rows (JSON):\n{json.dumps(rows, ensure_ascii=False)}\n\n"
        f"Answer with only a JSON array of exactly {len(rows)} strings, one per row in the same "
        "order. Use an empty string where there's nothing sensible to put."
    )
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]
    text = await ai.complete(await model(ai, db), messages, max_tokens=60 * len(rows) + 200)
    m = re.search(r"\[.*\]", text, re.S)
    try:
        items = json.loads(m[0]) if m else None
    except ValueError:
        items = None
    if not isinstance(items, list) or len(items) != len(rows):
        raise AIError(
            "The model didn't answer with one value per row. Try again, or try another model."
        )
    return {addr(top + i, col): ("" if v is None else str(v))[:1000] for i, v in enumerate(items)}
