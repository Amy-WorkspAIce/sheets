
import type { NumberFormat, Style, Value } from "./api";
import { render } from "./numfmt";

export function colName(index: number): string {
  let s = "";
  let n = index + 1;
  while (n) {
    const r = (n - 1) % 26;
    s = String.fromCharCode(65 + r) + s;
    n = Math.floor((n - 1) / 26);
  }
  return s;
}

export function colIndex(letters: string): number {
  let n = 0;
  for (const ch of letters.toUpperCase()) n = n * 26 + (ch.charCodeAt(0) - 64);
  return n - 1;
}

export const addr = (r: number, c: number) => `${colName(c)}${r + 1}`;

export function parseAddr(a: string): [number, number] | null {
  const m = /^\$?([A-Za-z]{1,2})\$?(\d+)$/.exec(a.trim());
  return m ? [Number(m[2]) - 1, colIndex(m[1])] : null;
}

export type Rect = { top: number; left: number; bottom: number; right: number };

export function rectOf(a: [number, number], b: [number, number]): Rect {
  return { top: Math.min(a[0], b[0]), left: Math.min(a[1], b[1]), bottom: Math.max(a[0], b[0]), right: Math.max(a[1], b[1]) };
}

export function rectName(r: Rect): string {
  const a = addr(r.top, r.left);
  return r.top === r.bottom && r.left === r.right ? a : `${a}:${addr(r.bottom, r.right)}`;
}

export function* cellsIn(r: Rect): Generator<[number, number]> {
  for (let row = r.top; row <= r.bottom; row++) for (let c = r.left; c <= r.right; c++) yield [row, c];
}

const EPOCH = Date.UTC(1899, 11, 30);

/** How a value shows in a cell, with its number format (the same rules as the server).
 * A custom format is an Excel pattern (see numfmt.ts). */
export function display(value: Value | undefined, nf?: NumberFormat, fmt?: string): string {
  if (value === null || value === undefined) return "";
  if (nf === "custom" && fmt && !isError(value)) return render(value, fmt);
  if (typeof value === "boolean") return value ? "TRUE" : "FALSE";
  if (typeof value === "string") return value;
  switch (nf) {
    case "percent":
      return `${(value * 100).toLocaleString("en-US", { maximumFractionDigits: 2 })}%`;
    case "currency":
      return `${value < 0 ? "-" : ""}$${Math.abs(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    case "number":
      return value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    case "integer":
      return value.toLocaleString("en-US", { maximumFractionDigits: 0 });
    case "date": {
      const d = new Date(EPOCH + Math.floor(value) * 86400000);
      return Number.isNaN(d.getTime()) ? "#NUM!" : d.toISOString().slice(0, 10);
    }
    default:
      return Number.isInteger(value) ? String(value) : String(Number(value.toPrecision(10)));
  }
}

export const isError = (v: Value | undefined) => typeof v === "string" && /^#(DIV\/0!|REF!|NAME\?|VALUE!|N\/A|NUM!|CIRC!)$/.test(v);

/** Where a value sits in its cell unless styled: numbers right, booleans and errors centered. */
export function alignOf(v: Value | undefined, style?: Style): "left" | "center" | "right" {
  if (style?.align) return style.align;
  if (typeof v === "number") return "right";
  if (typeof v === "boolean" || isError(v)) return "center";
  return "left";
}

/** A formula copied to another place: its relative references move with it ($ pins them),
 * text in quotes stays as it is. */
export function shiftFormula(raw: string, dr: number, dc: number): string {
  if (!raw.startsWith("=") || (!dr && !dc)) return raw;
  return raw
    .split(/("(?:[^"]|"")*")/)
    .map((part, i) =>
      i % 2
        ? part
        : part.replace(/(?<![A-Za-z_\d.])(\$?)([A-Za-z]{1,2})(\$?)(\d+)(?![\d(A-Za-z_])/g, (_m, dcol, col, drow, row) => {
            const c = dcol ? colIndex(col) : colIndex(col) + dc;
            const r = drow ? Number(row) - 1 : Number(row) - 1 + dr;
            if (c < 0 || r < 0) return "#REF!";
            return `${dcol}${colName(c)}${drow}${r + 1}`;
          }),
    )
    .join("");
}

/** Text copied from a spreadsheet (tab-separated, quotes around cells with tabs or newlines). */
export function parseTsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let quoted = false;
  const t = text.replace(/\r\n?/g, "\n").replace(/\n$/, "");
  for (let i = 0; i < t.length; i++) {
    const ch = t[i];
    if (quoted) {
      if (ch === '"' && t[i + 1] === '"') {
        cell += '"';
        i++;
      } else if (ch === '"') quoted = false;
      else cell += ch;
    } else if (ch === '"' && cell === "") quoted = true;
    else if (ch === "\t") {
      row.push(cell);
      cell = "";
    } else if (ch === "\n") {
      row.push(cell);
      rows.push(row);
      row = [];
      cell = "";
    } else cell += ch;
  }
  row.push(cell);
  rows.push(row);
  return rows;
}

export function toTsv(rows: string[][]): string {
  return rows.map((r) => r.map((c) => (/[\t\n"]/.test(c) ? `"${c.replace(/"/g, '""')}"` : c)).join("\t")).join("\n");
}
