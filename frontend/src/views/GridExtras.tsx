import { useEffect, useRef, useState } from "react";
import type { Api, BorderLine, CfRule, CfType, Chart, ChartType, Compare, Criterion, Sheet, Style, ValidationRule, ValidationType, Value } from "../api";
import { addr, cellsIn, colIndex, parseAddr, type Rect } from "../grid";
import { Icon } from "@amy-workspaice/suite/icons";


export function parseRange(text: string): Rect | null {
  const [a, b] = text.split(":");
  const p = parseAddr(a ?? "");
  const q = parseAddr(b ?? a ?? "");
  if (!p || !q) return null;
  return { top: Math.min(p[0], q[0]), left: Math.min(p[1], q[1]), bottom: Math.max(p[0], q[0]), right: Math.max(p[1], q[1]) };
}

const shown = (v: Value | undefined) => (v === null || v === undefined ? "" : typeof v === "boolean" ? (v ? "TRUE" : "FALSE") : typeof v === "number" ? String(Number(v.toPrecision(10))) : v);


function num(v: string | number | undefined): number | null {
  if (typeof v === "number") return v;
  const n = Number(String(v ?? "").replace(/[,$%]/g, ""));
  return v !== undefined && String(v).trim() !== "" && Number.isFinite(n) ? n : null;
}

function compare(v: Value | undefined, op: string, target: string | number | undefined): boolean {
  const t = num(target);
  let a: number | string;
  let b: number | string;
  if (t !== null) {
    if (typeof v !== "number") return op === "<>";
    a = v;
    b = t;
  } else {
    a = shown(v).toLowerCase();
    b = String(target ?? "").toLowerCase();
  }
  return { ">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b, "=": a === b, "<>": a !== b }[op] ?? true;
}

/** Whether a row passes a filter (the same rules as the server's). */
export function rowPasses(values: Record<string, Value>, r: number, criteria: Record<string, Criterion>): boolean {
  for (const [letter, c] of Object.entries(criteria)) {
    const v = values[`${letter}${r + 1}`];
    const text = shown(v);
    if (c.values && !c.values.includes(text)) return false;
    if (c.contains && !text.toLowerCase().includes(c.contains.toLowerCase())) return false;
    if (c.op && !compare(v, c.op, c.value)) return false;
  }
  return true;
}


export type CellLook = { bg?: string; color?: string; b?: boolean };

function mix(a: string, b: string, t: number): string {
  const p = (h: string, i: number) => parseInt(h.slice(1 + i * 2, 3 + i * 2), 16);
  const c = [0, 1, 2].map((i) => Math.round(p(a, i) + (p(b, i) - p(a, i)) * t));
  return `#${c.map((x) => x.toString(16).padStart(2, "0")).join("")}`;
}

/** How each cell looks under the sheet's conditional formats (later rules win). */
export function cfLooks(sheet: Sheet, values: Record<string, Value>): Record<string, CellLook> {
  const out: Record<string, CellLook> = {};
  for (const rule of sheet.cf ?? []) {
    const rng = parseRange(rule.range);
    if (!rng) continue;
    if ((rng.bottom - rng.top + 1) * (rng.right - rng.left + 1) > 50000) continue;
    if (rule.type === "color_scale") {
      const nums: [string, number][] = [];
      for (const [r, c] of cellsIn(rng)) {
        const v = values[addr(r, c)];
        if (typeof v === "number") nums.push([addr(r, c), v]);
      }
      if (!nums.length) continue;
      const lo = Math.min(...nums.map((n) => n[1]));
      const hi = Math.max(...nums.map((n) => n[1]));
      for (const [a, v] of nums) out[a] = { ...out[a], bg: mix(rule.low ?? "#eb6834", rule.high ?? "#1baf7a", hi === lo ? 1 : (v - lo) / (hi - lo)), color: "#111111" };
      continue;
    }
    for (const [r, c] of cellsIn(rng)) {
      const a = addr(r, c);
      if (matches(rule, values[a])) out[a] = { ...out[a], ...rule.style };
    }
  }
  return out;
}

export const COMPARES: [Compare, string][] = [
  ["greater", "Greater than"],
  ["less", "Less than"],
  ["greater_equal", "At least"],
  ["less_equal", "At most"],
  ["equal", "Equal to"],
  ["not_equal", "Not equal to"],
  ["between", "Between"],
  ["not_between", "Not between"],
];
const SYMBOL: Record<string, string> = { greater: ">", less: "<", greater_equal: ">=", less_equal: "<=", equal: "=", not_equal: "<>" };
const isCompare = (t: string): t is Compare => COMPARES.some(([c]) => c === t);
const two = (t: string) => t === "between" || t === "not_between";

/** The server's comparison (app.book.compare): numbers with numbers, else text ignoring case. */
export function compareTo(op: Compare, v: Value | undefined, a: string | number | undefined, b?: string | number): boolean {
  if (two(op)) {
    const [lo, hi] = [a, b].sort((x, y) => (num(x) ?? 0) - (num(y) ?? 0));
    const inside = compareTo("greater_equal", v, lo) && compareTo("less_equal", v, hi);
    return op === "between" ? inside : !inside;
  }
  return compare(v, SYMBOL[op], a);
}

function matches(rule: CfRule, v: Value | undefined): boolean {
  const blank = v === null || v === undefined || v === "";
  if (isCompare(rule.type)) return !blank && compareTo(rule.type, v, rule.value, rule.value2);
  switch (rule.type) {
    case "blank":
      return blank;
    case "not_blank":
      return !blank;
    case "text_contains":
      return !blank && shown(v).toLowerCase().includes(String(rule.value ?? "").toLowerCase());
    default:
      return false;
  }
}

/** The validation rule for a cell: the last one added that covers it (as on the server). */
export function ruleAt(sheet: Sheet, r: number, c: number): ValidationRule | null {
  const rules = sheet.validation ?? [];
  for (let i = rules.length - 1; i >= 0; i--) {
    const g = parseRange(rules[i].range);
    if (g && r >= g.top && r <= g.bottom && c >= g.left && c <= g.right) return rules[i];
  }
  return null;
}

/** A list rule's choices: its items, or the values shown in its source range. */
export function listItems(rule: ValidationRule, sheetName: string, valueAt: (sheet: string, a: string) => Value | undefined): string[] {
  if (rule.type !== "list") return [];
  if (rule.items) return rule.items;
  const m = /^(?:'((?:[^']|'')+)'|([^!]+))!(.+)$/.exec(rule.source ?? "");
  const name = m ? (m[1]?.replace(/''/g, "'") ?? m[2]) : sheetName;
  const g = parseRange(m ? m[3] : (rule.source ?? ""));
  if (!g) return [];
  const out: string[] = [];
  for (const [r, c] of cellsIn({ ...g, bottom: Math.min(g.bottom, g.top + 500) })) {
    const v = valueAt(name, addr(r, c));
    const t = shown(v);
    if (t !== "" && !out.includes(t)) out.push(t);
  }
  return out;
}

const DV_WHAT: Record<Exclude<ValidationType, "list">, string> = { number: "a number", whole: "a whole number", date: "a date", text_length: "text with a length" };

export function describeRule(rule: ValidationRule, items: string[]): string {
  if (rule.type === "list") return items.length ? `one of: ${items.slice(0, 10).join(", ")}${items.length > 10 ? ` (and ${items.length - 10} more)` : ""}` : "an item from its list";
  const name = COMPARES.find(([c]) => c === rule.op)?.[1].toLowerCase() ?? "";
  return `${DV_WHAT[rule.type]} ${name} ${rule.value}${two(rule.op ?? "") ? ` and ${rule.value2}` : ""}`;
}

const isoSerial = (iso: string | number | undefined) => {
  const m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(String(iso ?? ""));
  return m ? Math.round((Date.UTC(+m[1], +m[2] - 1, +m[3]) - Date.UTC(1899, 11, 30)) / 86400000) : num(iso ?? undefined);
};

/** Whether a cell's value breaks its rule (shown with a mark; the server refuses typed input
 * that breaks a refusing rule). */
export function breaks(rule: ValidationRule, v: Value | undefined, raw: string, items: string[]): boolean {
  if (raw === "" || v === null || v === undefined || v === "") return false;
  if (rule.type === "list") return !items.some((i) => i.toLowerCase() === shown(v).toLowerCase() || (typeof v === "number" && num(i) === v));
  if (rule.type === "text_length") return !compareTo(rule.op!, raw.startsWith("=") ? shown(v).length : raw.length, rule.value, rule.value2);
  if (typeof v !== "number" || (rule.type === "whole" && !Number.isInteger(v))) return true;
  if (rule.type === "date") return !compareTo(rule.op!, v, isoSerial(rule.value) ?? undefined, isoSerial(rule.value2) ?? undefined);
  return !compareTo(rule.op!, v, rule.value, rule.value2);
}

export const BORDER_PLACES: [string, string][] = [
  ["all", "All borders"],
  ["outer", "Outside borders"],
  ["thick", "Thick outside border"],
  ["inner", "Inside borders"],
  ["top", "Top border"],
  ["bottom", "Bottom border"],
  ["double", "Double bottom border"],
  ["left", "Left border"],
  ["right", "Right border"],
  ["none", "No borders"],
];

/** Style changes that draw borders on a range (the server's app.book.border_styles). */
export function borderStyles(g: Rect, place: string): Record<string, Style> {
  const where = place === "thick" ? "outer" : place === "double" ? "bottom" : place;
  const line: BorderLine = place === "thick" ? "thick" : place === "double" ? "double" : "thin";
  const out: Record<string, Style> = {};
  for (const [r, c] of cellsIn(g)) {
    if (where === "none") {
      out[addr(r, c)] = { bd: null, bdc: null };
      continue;
    }
    const edge = { t: r === g.top, b: r === g.bottom, l: c === g.left, r: c === g.right };
    const all = ["t", "r", "b", "l"] as const;
    const sides = {
      all: [...all],
      outer: all.filter((k) => edge[k]),
      inner: all.filter((k) => !edge[k]),
      top: edge.t ? ["t" as const] : [],
      bottom: edge.b ? ["b" as const] : [],
      left: edge.l ? ["l" as const] : [],
      right: edge.r ? ["r" as const] : [],
    }[where] ?? [];
    if (sides.length) out[addr(r, c)] = { bd: Object.fromEntries(sides.map((k) => [k, line])) };
  }
  return out;
}

const CSS_LINE: Record<BorderLine, string> = { thin: "1px solid", medium: "2px solid", thick: "3px solid", dashed: "1px dashed", dotted: "1px dotted", double: "3px double" };

/** The CSS for a cell's own borders, drawn over the grid lines. */
export function borderCss(st: Style | undefined): React.CSSProperties | null {
  if (!st?.bd) return null;
  const color = st.bdc ?? "var(--ink)";
  const css: React.CSSProperties = {};
  if (st.bd.t) css.borderTop = `${CSS_LINE[st.bd.t]} ${color}`;
  if (st.bd.r) css.borderRight = `${CSS_LINE[st.bd.r]} ${color}`;
  if (st.bd.b) css.borderBottom = `${CSS_LINE[st.bd.b]} ${color}`;
  if (st.bd.l) css.borderLeft = `${CSS_LINE[st.bd.l]} ${color}`;
  return css;
}

/** Dark or light text, whichever reads on a fill. */
export function inkOn(bg: string): string {
  const p = (i: number) => parseInt(bg.slice(1 + i * 2, 3 + i * 2), 16) / 255;
  const lum = 0.2126 * p(0) + 0.7152 * p(1) + 0.0722 * p(2);
  return lum > 0.55 ? "#111111" : "#ffffff";
}


export type MenuItem = { label: string; run: () => void; disabled?: boolean; danger?: boolean } | "sep";

export function ContextMenu({ x, y, items, onClose }: { x: number; y: number; items: MenuItem[]; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState({ x, y });
  useEffect(() => {
    const el = ref.current;
    if (el) setPos({ x: Math.min(x, innerWidth - el.offsetWidth - 8), y: Math.min(y, innerHeight - el.offsetHeight - 8) });
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !ref.current?.contains(e.target as Node)) onClose();
    };
    addEventListener("mousedown", close);
    addEventListener("keydown", close);
    return () => {
      removeEventListener("mousedown", close);
      removeEventListener("keydown", close);
    };
  }, [x, y, onClose]);
  return (
    <div className="ctx-menu" role="menu" ref={ref} style={{ left: pos.x, top: pos.y }}>
      {items.map((it, i) =>
        it === "sep" ? (
          <hr key={i} />
        ) : (
          <button
            key={i}
            role="menuitem"
            className={it.danger ? "danger" : ""}
            disabled={it.disabled}
            onClick={() => {
              onClose();
              it.run();
            }}
          >
            {it.label}
          </button>
        ),
      )}
    </div>
  );
}

/** The dropdown on a filtered column's header: sort, pick values, or a condition. */
export function FilterMenu({
  x,
  y,
  letter,
  rng,
  values,
  current,
  onApply,
  onSort,
  onRemove,
  onClose,
}: {
  x: number;
  y: number;
  letter: string;
  rng: Rect;
  values: Record<string, Value>;
  current?: Criterion;
  onApply: (c: Criterion | null) => void;
  onSort: (desc: boolean) => void;
  onRemove: () => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const col = colIndex(letter);
  const all = [...new Set(Array.from({ length: rng.bottom - rng.top }, (_, i) => shown(values[addr(rng.top + 1 + i, col)])))].sort((a, b) =>
    a.localeCompare(b, undefined, { numeric: true }),
  );
  const [picked, setPicked] = useState<Set<string>>(new Set(current?.values ?? all));
  const [contains, setContains] = useState(current?.contains ?? "");
  const [op, setOp] = useState<Criterion["op"] | "">(current?.op ?? "");
  const [value, setValue] = useState(current?.value === undefined ? "" : String(current.value));
  useEffect(() => {
    const close = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && onClose();
    addEventListener("mousedown", close);
    return () => removeEventListener("mousedown", close);
  }, [onClose]);

  function apply() {
    const c: Criterion = {};
    if (picked.size < all.length) c.values = [...picked];
    if (contains.trim()) c.contains = contains.trim();
    if (op && value.trim()) {
      c.op = op;
      c.value = value.trim();
    }
    onApply(Object.keys(c).length ? c : null);
    onClose();
  }

  return (
    <div className="ctx-menu filter-menu" ref={ref} style={{ left: Math.min(x, innerWidth - 270), top: y }}>
      <button onClick={() => (onSort(false), onClose())}>Sort A → Z</button>
      <button onClick={() => (onSort(true), onClose())}>Sort Z → A</button>
      <hr />
      <label className="small">
        Contains <input value={contains} onChange={(e) => setContains(e.target.value)} />
      </label>
      <div className="filter-cond small">
        <select value={op} onChange={(e) => setOp(e.target.value as Criterion["op"] | "")} aria-label="Condition">
          <option value="">Condition…</option>
          {[">", "<", ">=", "<=", "=", "<>"].map((o) => (
            <option key={o} value={o}>
              {o}
            </option>
          ))}
        </select>
        <input value={value} onChange={(e) => setValue(e.target.value)} placeholder="Value" aria-label="Value" />
      </div>
      <div className="filter-values">
        <label className="small">
          <input type="checkbox" checked={picked.size === all.length} onChange={(e) => setPicked(new Set(e.target.checked ? all : []))} /> (Select all)
        </label>
        {all.slice(0, 300).map((v) => (
          <label key={v} className="small">
            <input
              type="checkbox"
              checked={picked.has(v)}
              onChange={(e) =>
                setPicked((s) => {
                  const n = new Set(s);
                  if (e.target.checked) n.add(v);
                  else n.delete(v);
                  return n;
                })
              }
            />{" "}
            {v === "" ? <em className="muted">(blank)</em> : v}
          </label>
        ))}
      </div>
      <div className="head-actions">
        <button className="primary" onClick={apply}>
          Apply
        </button>
        <button className="secondary" onClick={() => (onApply(null), onClose())}>
          Clear column
        </button>
        <button className="link small danger" onClick={() => (onRemove(), onClose())}>
          Remove filter
        </button>
      </div>
    </div>
  );
}


const SWATCHES = ["#e34948", "#eb6834", "#eda100", "#1baf7a", "#2a78d6", "#6250d6", "#e87ba4", "#ffffff", "#1d1b20"];
const CF_NAMES: [CfType, string][] = [
  ...COMPARES,
  ["text_contains", "Text contains"],
  ["blank", "Is empty"],
  ["not_blank", "Is not empty"],
  ["color_scale", "Color scale"],
];

export function CfDialog({ sheet, selection, onAdd, onDelete, onClose }: {
  sheet: Sheet;
  selection: string;
  onAdd: (rule: Partial<CfRule>) => void;
  onDelete: (id: string) => void;
  onClose: () => void;
}) {
  const [range, setRange] = useState(selection);
  const [type, setType] = useState<CfType>("greater");
  const [value, setValue] = useState("");
  const [value2, setValue2] = useState("");
  const [bg, setBg] = useState("#e34948");
  const [color, setColor] = useState("#ffffff");
  const [bold, setBold] = useState(false);
  const needs = isCompare(type) || type === "text_contains";
  return (
    <Dialog title="Conditional formatting" onClose={onClose}>
      {sheet.cf.length > 0 && (
        <ul className="cf-list">
          {sheet.cf.map((r) => (
            <li key={r.id}>
              <span className="cf-swatch" style={r.type === "color_scale" ? { background: `linear-gradient(90deg, ${r.low}, ${r.high})` } : { background: r.style?.bg, color: r.style?.color }}>
                Aa
              </span>
              <span className="small">
                {r.range}: {CF_NAMES.find((n) => n[0] === r.type)?.[1]} {r.value ?? ""}
                {two(r.type) ? ` and ${r.value2}` : ""}
              </span>
              <button className="link small danger" onClick={() => onDelete(r.id)} aria-label="Delete rule">
                <Icon name="close" size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}
      <form
        className="dialog-form"
        onSubmit={(e) => {
          e.preventDefault();
          onAdd(
            type === "color_scale"
              ? { range, type, low: bg, high: color === "#ffffff" ? "#1baf7a" : color }
              : { range, type, value: needs ? value : undefined, value2: two(type) ? value2 : undefined, style: { bg, color, b: bold } },
          );
        }}
      >
        <label className="field">
          <span className="field-label">Cells</span>
          <input value={range} onChange={(e) => setRange(e.target.value.toUpperCase())} />
        </label>
        <label className="field">
          <span className="field-label">When the value</span>
          <select value={type} onChange={(e) => setType(e.target.value as CfType)}>
            {CF_NAMES.map(([t, n]) => (
              <option key={t} value={t}>
                {n}
              </option>
            ))}
          </select>
        </label>
        {needs && (
          <div className="row-fields">
            <input value={value} onChange={(e) => setValue(e.target.value)} placeholder="Value" aria-label="Value" required />
            {two(type) && <input value={value2} onChange={(e) => setValue2(e.target.value)} placeholder="and" aria-label="Second value" required />}
          </div>
        )}
        <div className="field">
          <span className="field-label">{type === "color_scale" ? "Smallest → largest" : "Fill and text"}</span>
          <Swatches value={bg} onChange={setBg} />
          <Swatches value={color} onChange={setColor} />
          {type !== "color_scale" && (
            <label className="small">
              <input type="checkbox" checked={bold} onChange={(e) => setBold(e.target.checked)} /> Bold
            </label>
          )}
        </div>
        <div className="head-actions">
          <button className="primary" type="submit">
            Add rule
          </button>
          <button className="secondary" type="button" onClick={onClose}>
            Done
          </button>
        </div>
      </form>
    </Dialog>
  );
}

const DV_TYPES: [ValidationType, string][] = [
  ["list", "A list to pick from"],
  ["number", "A number"],
  ["whole", "A whole number"],
  ["date", "A date"],
  ["text_length", "Text of a length"],
];

/** Which input a range takes: a dropdown list, numbers, whole numbers, dates or a text length;
 * other input is refused, or only marked. */
export function ValidationDialog({ sheet, selection, describe, onAdd, onDelete, onClose }: {
  sheet: Sheet;
  selection: string;
  describe: (rule: ValidationRule) => string;
  onAdd: (rule: Partial<ValidationRule>) => void;
  onDelete: (id: string) => void;
  onClose: () => void;
}) {
  const [range, setRange] = useState(selection);
  const [type, setType] = useState<ValidationType>("list");
  const [fromCells, setFromCells] = useState(false);
  const [items, setItems] = useState("");
  const [source, setSource] = useState("");
  const [op, setOp] = useState<Compare>("between");
  const [value, setValue] = useState("");
  const [value2, setValue2] = useState("");
  const [reject, setReject] = useState(true);
  const [message, setMessage] = useState("");
  const rules = sheet.validation ?? [];
  return (
    <Dialog title="Limit what cells take" onClose={onClose}>
      {rules.length > 0 && (
        <ul className="cf-list">
          {rules.map((r) => (
            <li key={r.id}>
              <span className="small">
                {r.range}: {describe(r)} · {r.reject ? "refuses others" : "marks others"}
              </span>
              <button className="link small danger" onClick={() => onDelete(r.id)} aria-label={`Delete the rule on ${r.range}`}>
                <Icon name="close" size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}
      <form
        className="dialog-form"
        onSubmit={(e) => {
          e.preventDefault();
          const base = { range, type, reject, message: message.trim() || undefined };
          if (type === "list") onAdd(fromCells ? { ...base, source } : { ...base, items: items.split(/[\n,]/).map((i) => i.trim()).filter(Boolean) });
          else onAdd({ ...base, op, value, value2: two(op) ? value2 : undefined });
        }}
      >
        <label className="field">
          <span className="field-label">Cells</span>
          <input value={range} onChange={(e) => setRange(e.target.value.toUpperCase())} />
        </label>
        <label className="field">
          <span className="field-label">Take</span>
          <select value={type} onChange={(e) => setType(e.target.value as ValidationType)}>
            {DV_TYPES.map(([t, n]) => (
              <option key={t} value={t}>
                {n}
              </option>
            ))}
          </select>
        </label>
        {type === "list" ? (
          <>
            <div className="row-fields small">
              <label>
                <input type="radio" checked={!fromCells} onChange={() => setFromCells(false)} /> Items I type
              </label>
              <label>
                <input type="radio" checked={fromCells} onChange={() => setFromCells(true)} /> The values in cells
              </label>
            </div>
            {fromCells ? (
              <input value={source} onChange={(e) => setSource(e.target.value)} placeholder="Like G1:G10 or Lists!A1:A20" aria-label="Cells with the choices" required />
            ) : (
              <textarea value={items} onChange={(e) => setItems(e.target.value)} placeholder={"One per line, or separated by commas"} aria-label="Choices" rows={4} required />
            )}
          </>
        ) : (
          <div className="row-fields">
            <select value={op} onChange={(e) => setOp(e.target.value as Compare)} aria-label="Comparison">
              {COMPARES.map(([c, n]) => (
                <option key={c} value={c}>
                  {n}
                </option>
              ))}
            </select>
            <input type={type === "date" ? "date" : "text"} value={value} onChange={(e) => setValue(e.target.value)} placeholder={type === "text_length" ? "Characters" : "Value"} aria-label="Value" required />
            {two(op) && <input type={type === "date" ? "date" : "text"} value={value2} onChange={(e) => setValue2(e.target.value)} placeholder="and" aria-label="Second value" required />}
          </div>
        )}
        <div className="row-fields small">
          <label>
            <input type="radio" checked={reject} onChange={() => setReject(true)} /> Refuse anything else
          </label>
          <label>
            <input type="radio" checked={!reject} onChange={() => setReject(false)} /> Allow it, but mark it
          </label>
        </div>
        <label className="field">
          <span className="field-label">Message when it doesn't fit (optional)</span>
          <input value={message} onChange={(e) => setMessage(e.target.value)} maxLength={200} />
        </label>
        <div className="head-actions">
          <button className="primary" type="submit">
            Add rule
          </button>
          <button className="secondary" type="button" onClick={onClose}>
            Done
          </button>
        </div>
      </form>
    </Dialog>
  );
}

/** A small picker under a toolbar button: colors, or none. */
export function ColorMenu({ x, y, label, onPick, onClose }: { x: number; y: number; label: string; onPick: (c: string | null) => void; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !ref.current?.contains(e.target as Node)) onClose();
    };
    addEventListener("mousedown", close);
    addEventListener("keydown", close);
    return () => {
      removeEventListener("mousedown", close);
      removeEventListener("keydown", close);
    };
  }, [onClose]);
  return (
    <div className="ctx-menu color-menu" role="dialog" aria-label={label} ref={ref} style={{ left: Math.min(x, innerWidth - 230), top: y }}>
      <span className="swatches">
        {[...SWATCHES, ...LIGHT].map((c) => (
          <button type="button" key={c} className="swatch" style={{ background: c }} aria-label={c} title={c} onClick={() => (onPick(c), onClose())} />
        ))}
      </span>
      <button onClick={() => (onPick(null), onClose())}>None</button>
    </div>
  );
}

/** A list rule's dropdown on its cell: pick one of the choices. */
export function PickList({ x, y, items, current, onPick, onClose }: { x: number; y: number; items: string[]; current: string; onPick: (v: string) => void; onClose: () => void }) {
  return (
    <ContextMenu
      x={x}
      y={y}
      onClose={onClose}
      items={items.length ? items.map((i) => ({ label: i === current ? `✓ ${i}` : i, run: () => onPick(i) })) : [{ label: "No choices yet", run: () => {}, disabled: true }]}
    />
  );
}

const LIGHT = ["#fde2e1", "#fde7d9", "#fff3c4", "#d9f2e6", "#dbe9fb", "#e6e1fb", "#f1f1f1", "#bdbdbd"];

function Swatches({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <span className="swatches">
      {SWATCHES.map((c) => (
        <button type="button" key={c} className={`swatch ${value === c ? "on" : ""}`} style={{ background: c }} aria-label={c} onClick={() => onChange(c)} />
      ))}
    </span>
  );
}

const CHART_NAMES: [ChartType, string][] = [
  ["bar", "Columns"],
  ["horizontal_bar", "Bars"],
  ["stacked_bar", "Stacked columns"],
  ["line", "Line"],
  ["area", "Area"],
  ["pie", "Pie"],
  ["scatter", "Scatter"],
];

export function ChartDialog({ range, onCreate, onClose }: { range: string; onCreate: (c: Partial<Chart>) => void; onClose: () => void }) {
  const [r, setR] = useState(range);
  const [type, setType] = useState<ChartType>("bar");
  const [title, setTitle] = useState("");
  const [seriesIn, setSeriesIn] = useState<"columns" | "rows">("columns");
  const [header, setHeader] = useState(true);
  return (
    <Dialog title="Insert chart" onClose={onClose}>
      <form
        className="dialog-form"
        onSubmit={(e) => {
          e.preventDefault();
          onCreate({ range: r, type, title, series_in: seriesIn, header });
          onClose();
        }}
      >
        <label className="field">
          <span className="field-label">Data</span>
          <input value={r} onChange={(e) => setR(e.target.value.toUpperCase())} />
        </label>
        <label className="field">
          <span className="field-label">Type</span>
          <select value={type} onChange={(e) => setType(e.target.value as ChartType)}>
            {CHART_NAMES.map(([t, n]) => (
              <option key={t} value={t}>
                {n}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="field-label">Title</span>
          <input value={title} onChange={(e) => setTitle(e.target.value)} />
        </label>
        <div className="row-fields small">
          <label>
            <input type="radio" checked={seriesIn === "columns"} onChange={() => setSeriesIn("columns")} /> Series in columns
          </label>
          <label>
            <input type="radio" checked={seriesIn === "rows"} onChange={() => setSeriesIn("rows")} /> In rows
          </label>
          <label>
            <input type="checkbox" checked={header} onChange={(e) => setHeader(e.target.checked)} /> First row/column names the series
          </label>
        </div>
        <div className="head-actions">
          <button className="primary" type="submit">
            Insert
          </button>
          <button className="secondary" type="button" onClick={onClose}>
            Cancel
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    addEventListener("keydown", esc);
    return () => removeEventListener("keydown", esc);
  }, [onClose]);
  return (
    <>
      <div className="dialog-scrim" onClick={onClose} />
      <div className="dialog card" role="dialog" aria-label={title}>
        <div className="section-head">
          <h2>{title}</h2>
          <button className="link" onClick={onClose} aria-label="Close">
            <Icon name="close" />
          </button>
        </div>
        {children}
      </div>
    </>
  );
}


type Geometry = { left: (c: number) => number; top: (r: number) => number; cellAt: (x: number, y: number) => [number, number] };

/** Charts float over the grid at their anchor cell; drag to move, drag the corner to resize. */
export function ChartLayer({ charts, geo, onUpdate, onDelete }: {
  charts: Chart[];
  geo: Geometry;
  onUpdate: (id: string, fields: Partial<Chart>) => void;
  onDelete: (id: string) => void;
}) {
  const [drag, setDrag] = useState<{ id: string; dx: number; dy: number; dw: number; dh: number } | null>(null);

  function start(e: React.PointerEvent, ch: Chart, mode: "move" | "size") {
    if (e.button !== 0) return;
    e.stopPropagation();
    const touch = e.pointerType !== "mouse";
    if (!touch) e.preventDefault();
    const id = e.pointerId;
    const x0 = e.clientX;
    const y0 = e.clientY;
    let active = !touch;
    let last = { dx: 0, dy: 0, dw: 0, dh: 0 };
    const timer = touch
      ? window.setTimeout(() => {
          active = true;
          navigator.vibrate?.(15);
          setDrag({ id: ch.id, ...last });
        }, 350)
      : 0;
    const move = (ev: PointerEvent) => {
      if (ev.pointerId !== id) return;
      const d = ev.clientX - x0;
      const f = ev.clientY - y0;
      if (!active) {
        if (Math.hypot(d, f) > 8) stop();
        return;
      }
      ev.preventDefault();
      last = mode === "move" ? { dx: d, dy: f, dw: 0, dh: 0 } : { dx: 0, dy: 0, dw: d, dh: f };
      setDrag({ id: ch.id, ...last });
    };
    const noScroll = (ev: TouchEvent) => {
      if (active) ev.preventDefault();
    };
    const stop = () => {
      clearTimeout(timer);
      removeEventListener("pointermove", move);
      removeEventListener("pointerup", up);
      removeEventListener("pointercancel", stop);
      removeEventListener("touchmove", noScroll);
      setDrag(null);
    };
    const up = (ev: PointerEvent) => {
      if (ev.pointerId !== id) return;
      const was = active;
      stop();
      if (!was) return;
      const p = parseAddr(ch.anchor) ?? [0, 0];
      if (mode === "move" && (Math.abs(last.dx) > 3 || Math.abs(last.dy) > 3)) {
        const [r, c] = geo.cellAt(geo.left(p[1]) + last.dx + 4, geo.top(p[0]) + last.dy + 4);
        onUpdate(ch.id, { anchor: addr(r, c) });
      } else if (mode === "size" && (last.dw || last.dh)) {
        onUpdate(ch.id, { width: Math.max(200, Math.round(ch.width + last.dw)), height: Math.max(150, Math.round(ch.height + last.dh)) });
      }
    };
    addEventListener("pointermove", move, { passive: false });
    addEventListener("pointerup", up);
    addEventListener("pointercancel", stop);
    addEventListener("touchmove", noScroll, { passive: false });
  }

  return (
    <>
      {charts.map((ch) => {
        const p = parseAddr(ch.anchor) ?? [0, 0];
        const d = drag?.id === ch.id ? drag : { dx: 0, dy: 0, dw: 0, dh: 0 };
        return (
          <figure
            key={ch.id}
            className="sheet-chart"
            style={{ left: geo.left(p[1]) + d.dx, top: geo.top(p[0]) + d.dy, width: ch.width + d.dw, height: ch.height + d.dh }}
            onPointerDown={(e) => start(e, ch, "move")}
          >
            {ch.src && <img src={ch.src} alt={ch.title || `${ch.type} chart of ${ch.range}`} draggable={false} />}
            <button className="chart-x" aria-label="Delete chart" title="Delete chart" onPointerDown={(e) => e.stopPropagation()} onClick={() => onDelete(ch.id)}>
              <Icon name="close" size={12} />
            </button>
            <span className="chart-size" onPointerDown={(e) => start(e, ch, "size")} aria-hidden />
          </figure>
        );
      })}
    </>
  );
}


export function AiPanel({ api, wbId, sheet, selection, focus, onFill, onClose, onError }: {
  api: Api;
  wbId: string;
  sheet: Sheet;
  selection: Rect;
  focus: [number, number];
  onFill: (cells: Record<string, string>) => void;
  onClose: () => void;
  onError: (e: unknown) => void;
}) {
  const [tab, setTab] = useState<"ask" | "fill">("ask");
  const [question, setQuestion] = useState("");
  const [instruction, setInstruction] = useState("");
  const [answer, setAnswer] = useState("");
  const [preview, setPreview] = useState<Record<string, string> | null>(null);
  const [busy, setBusy] = useState(false);
  const range = addr(selection.top, selection.left) + (selection.top === selection.bottom && selection.left === selection.right ? "" : `:${addr(selection.bottom, selection.right)}`);
  const focusAddr = addr(focus[0], focus[1]);
  const isFormula = (sheet.cells[focusAddr] ?? "").startsWith("=");
  const oneColumn = selection.left === selection.right;

  async function run<T>(f: () => Promise<T>, done: (v: T) => void) {
    setBusy(true);
    try {
      done(await f());
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <aside className="revisions ai-panel" aria-label="AI">
      <div className="section-head">
        <h2 className="label">AI</h2>
        <button className="link" onClick={onClose} aria-label="Close AI">
          <Icon name="close" />
        </button>
      </div>
      <div className="segmented small" role="group">
        <button className={tab === "ask" ? "active" : ""} onClick={() => setTab("ask")}>
          Ask
        </button>
        <button className={tab === "fill" ? "active" : ""} onClick={() => setTab("fill")}>
          Fill with AI
        </button>
      </div>
      {tab === "ask" ? (
        <>
          <form
            className="dialog-form"
            onSubmit={(e) => {
              e.preventDefault();
              if (question.trim()) void run(() => api.aiAsk({ workbook: wbId, sheet: sheet.id, range, question }), (r) => setAnswer(r.answer));
            }}
          >
            <textarea rows={3} value={question} onChange={(e) => setQuestion(e.target.value)} placeholder={`Ask about this sheet or the selection (${range})`} />
            <div className="head-actions">
              <button className="primary" disabled={busy || !question.trim()}>
                {busy ? "Thinking…" : "Ask"}
              </button>
              {isFormula && (
                <button
                  type="button"
                  className="secondary"
                  disabled={busy}
                  onClick={() => void run(() => api.aiExplain({ workbook: wbId, sheet: sheet.id, cell: focusAddr }), (r) => setAnswer(r.answer))}
                >
                  Explain {focusAddr}
                </button>
              )}
            </div>
          </form>
          {answer && <div className="ai-answer">{answer}</div>}
        </>
      ) : (
        <>
          <p className="muted small">
            Select the empty cells of one column, say what goes in them, and AI fills each row from the rest of it. You see the values before anything is written.
          </p>
          <form
            className="dialog-form"
            onSubmit={(e) => {
              e.preventDefault();
              if (instruction.trim() && oneColumn) void run(() => api.aiFill({ workbook: wbId, sheet: sheet.id, range, instruction }), (r) => setPreview(r.cells));
            }}
          >
            <textarea rows={3} value={instruction} onChange={(e) => setInstruction(e.target.value)} placeholder='e.g. "the country of the city in column B"' />
            <div className="head-actions">
              <button className="primary" disabled={busy || !instruction.trim() || !oneColumn}>
                {busy ? "Working…" : `Fill ${range}`}
              </button>
            </div>
            {!oneColumn && <p className="small warn">Select cells in one column.</p>}
          </form>
          {preview && (
            <div className="ai-preview">
              <ul>
                {Object.entries(preview).map(([a, v]) => (
                  <li key={a} className="small">
                    <span className="muted">{a}</span> {v || <em className="muted">(empty)</em>}
                  </li>
                ))}
              </ul>
              <div className="head-actions">
                <button
                  className="primary"
                  onClick={() => {
                    onFill(preview);
                    setPreview(null);
                  }}
                >
                  Write these
                </button>
                <button className="secondary" onClick={() => setPreview(null)}>
                  Discard
                </button>
              </div>
            </div>
          )}
        </>
      )}
    </aside>
  );
}

