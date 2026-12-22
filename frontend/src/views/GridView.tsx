import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Route } from "../App";
import { ago, applyDelta, whoDid, type Api, type Chart, type Criterion, type NumberFormat, type Op, type Revision, type Sheet, type Style, type ValidationRule, type Value, type Workbook } from "../api";
import { follow } from "../events";
import {
  addr,
  alignOf,
  cellsIn,
  colName,
  display,
  isError,
  parseTsv,
  rectName,
  rectOf,
  shiftFormula,
  toTsv,
  type Rect,
} from "../grid";
import { Icon, type IconName } from "@amy-workspaice/suite/icons";
import { ShareButton } from "@amy-workspaice/suite/share";
import {
  AiPanel,
  BORDER_PLACES,
  borderCss,
  borderStyles,
  breaks,
  cfLooks,
  ChartDialog,
  ChartLayer,
  CfDialog,
  ColorMenu,
  ContextMenu,
  describeRule,
  FilterMenu,
  inkOn,
  listItems,
  parseRange,
  PickList,
  rowPasses,
  ruleAt,
  ValidationDialog,
  type MenuItem,
} from "./GridExtras";
import { useFeature } from "@amy-workspaice/suite/theme";
import { confirmDialog, promptDialog } from "@amy-workspaice/suite/dialog";

type Props = { api: Api; id: string; onError: (e: unknown) => void; go: (r: Route) => void };

const ROW_H = 26;
const HEAD_W = 52;
const DEFAULT_W = 100;
const OVERSCAN = 8;
const CLIENT = Math.random().toString(36).slice(2, 10);

type Pos = [number, number];
type Editing = { r: number; c: number; text: string; from: "cell" | "bar" };
type Change = { forward: Op[]; backward: Op[] };
type Clip = { text: string; rows: string[][]; origin: Pos };
type Menu = { x: number; y: number; items: MenuItem[] };
type FilterOpen = { x: number; y: number; letter: string };
const STRUCTURAL = new Set(["insert_rows", "delete_rows", "insert_cols", "delete_cols", "sort", "merge", "unmerge"]);

const FORMATS: [NumberFormat, string][] = [
  ["general", "Automatic"],
  ["number", "Number 1,000.00"],
  ["integer", "Whole 1,000"],
  ["percent", "Percent 10%"],
  ["currency", "Currency $1.00"],
  ["date", "Date 2026-01-31"],
  ["text", "Plain text"],
  ["custom", "Custom…"],
];

/** Apply cell, style and width operations locally, so typing shows at once. */
function applyLocal(sheets: Sheet[], ops: Op[]): Sheet[] {
  const next = sheets.map((s) => ({ ...s, cells: { ...s.cells }, styles: { ...s.styles }, widths: { ...s.widths } }));
  for (const op of ops) {
    if (op.op !== "set" && op.op !== "style" && op.op !== "width") continue;
    const s = next.find((x) => x.id === op.sheet);
    if (!s) continue;
    if (op.op === "set") {
      for (const [a, v] of Object.entries(op.cells)) {
        if (v === null || v === "") delete s.cells[a];
        else s.cells[a] = v;
      }
    } else if (op.op === "style") {
      for (const [a, st] of Object.entries(op.cells)) {
        if (!st) {
          delete s.styles[a];
          continue;
        }
        const old = s.styles[a] ?? {};
        const merged: Style = { ...old, ...st };
        if (st.bd) merged.bd = Object.fromEntries(Object.entries({ ...old.bd, ...st.bd }).filter(([, v]) => v));
        for (const k of Object.keys(st) as (keyof Style)[]) {
          if (st[k] === undefined || st[k] === null || st[k] === false || st[k] === "general") delete merged[k];
        }
        if (st.nf && st.nf !== "custom") delete merged.fmt;
        if (merged.bd && !Object.keys(merged.bd).length) delete merged.bd;
        if (!merged.bd) delete merged.bdc;
        if (Object.keys(merged).length) s.styles[a] = merged;
        else delete s.styles[a];
      }
    } else s.widths[op.col] = op.px;
  }
  return next;
}

/**
 * One workbook: the grid, formula bar, toolbar and sheet tabs. Every change is sent as a small
 * operation and computed on the server (values come back with each answer); changes by Amy or
 * another tab show up live.
 */
export function GridView({ api, id, onError, go }: Props) {
  const [wb, setWb] = useState<Workbook | null>(null);
  const chartsOn = useFeature("charts");
  const aiOn = useFeature("ai");
  const [accounts, setAccounts] = useState(false);
  const viewOnly = useRef(false);
  viewOnly.current = wb?.role === "viewer";
  useEffect(() => {
    api.system().then((s) => setAccounts(!!s.accounts), () => {});
  }, [api]);
  const [sheetId, setSheetId] = useState("");
  const [anchor, setAnchor] = useState<Pos>([0, 0]);
  const [focus, setFocus] = useState<Pos>([0, 0]);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [status, setStatus] = useState<"saved" | "saving" | "error">("saved");
  const [notice, setNotice] = useState("");
  const [title, setTitle] = useState("");
  const [panel, setPanel] = useState(false);
  const [view, setView] = useState({ top: 0, height: 800 });
  const [dragWidth, setDragWidth] = useState<{ col: string; px: number } | null>(null);
  const [menu, setMenu] = useState<Menu | null>(null);
  const [filterOpen, setFilterOpen] = useState<FilterOpen | null>(null);
  const [dialog, setDialog] = useState<"cf" | "chart" | "dv" | null>(null);
  const [colorOpen, setColorOpen] = useState<{ x: number; y: number; key: "bg" | "color" } | null>(null);
  const [pick, setPick] = useState<{ x: number; y: number; r: number; c: number } | null>(null);
  const [aiOpen, setAiOpen] = useState(false);

  const scroller = useRef<HTMLDivElement>(null);
  const gridEl = useRef<HTMLDivElement>(null);
  const cellInput = useRef<HTMLInputElement>(null);
  const queue = useRef<Promise<void>>(Promise.resolve());
  const pending = useRef(0);
  const history = useRef<{ undo: Change[]; redo: Change[] }>({ undo: [], redo: [] });
  const clip = useRef<Clip | null>(null);
  const selecting = useRef(false);
  const editingRef = useRef<Editing | null>(null);
  editingRef.current = editing;

  const sheet = wb?.data.sheets.find((s) => s.id === sheetId) ?? wb?.data.sheets[0];
  const values = (sheet && wb?.values[sheet.id]) || {};
  const sel: Rect = rectOf(anchor, focus);

  const load = useCallback(
    async (quiet = false) => {
      try {
        const next = await api.workbook(id);
        setWb(next);
        setTitle(next.title);
        setSheetId((cur) => (next.data.sheets.some((s) => s.id === cur) ? cur : next.data.sheets[0].id));
      } catch (e) {
        if (!quiet) onError(e);
      }
    },
    [api, id, onError],
  );

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(
    () =>
      follow(api, id, (e) => {
        if (e.client === CLIENT) return;
        if (e.type === "deleted") {
          setNotice("This workbook was moved to the trash.");
          return;
        }
        const reload = () => {
          if (pending.current || editingRef.current) return void setTimeout(reload, 500);
          void load(true);
          if (e.by === "amy") {
            setNotice("Amy just updated this workbook.");
            setTimeout(() => setNotice(""), 5000);
          }
        };
        reload();
      }),
    [api, id, load],
  );

  /** Send operations (after showing them locally), in order. */
  const send = useCallback(
    (ops: Op[], extra: { title?: string } = {}, record: Op[] | null = null) => {
      if (!ops.length && !extra.title) return;
      if (viewOnly.current) {
        setNotice("You can only view this workbook. Ask its owner (Share shows who) if you need to change it.");
        return;
      }
      if (ops.some((o) => STRUCTURAL.has(o.op))) {
        history.current = { undo: [], redo: [] };
        record = null;
      }
      if (record) {
        history.current.undo.push({ forward: ops, backward: record });
        history.current.undo.splice(0, history.current.undo.length - 200);
        history.current.redo = [];
      }
      setWb((w) => (w ? { ...w, data: { sheets: applyLocal(w.data.sheets, ops) } } : w));
      pending.current++;
      setStatus("saving");
      queue.current = queue.current.then(async () => {
        try {
          const res = await api.editDelta(id, ops, { ...extra, client: CLIENT });
          pending.current--;
          let stale = false;
          setWb((w) => {
            const next = w && applyDelta(w, res);
            if (!next) {
              stale = true;
              return w;
            }
            return pending.current ? { ...next, data: w!.data } : next;
          });
          if (stale) void load(true);
          if (!pending.current) setStatus("saved");
        } catch (e) {
          pending.current--;
          setStatus("error");
          onError(e);
          void load(true);
        }
      });
    },
    [api, id, onError, load],
  );


  function rawAt(r: number, c: number) {
    return sheet?.cells[addr(r, c)] ?? "";
  }

  function setCells(cells: Record<string, string | null>) {
    if (!sheet) return;
    const before: Record<string, string | null> = {};
    const after: Record<string, string | null> = {};
    for (const [a, v] of Object.entries(cells)) {
      const old = sheet.cells[a] ?? null;
      const now = v === "" ? null : v;
      if (old === now) continue;
      before[a] = old;
      after[a] = now;
    }
    if (!Object.keys(after).length) return;
    send([{ op: "set", sheet: sheet.id, cells: after }], {}, [{ op: "set", sheet: sheet.id, cells: before }]);
  }

  function setStyles(style: Style) {
    if (!sheet) return;
    const prev: Record<string, Style | null> = {};
    const restore: Record<string, Style> = {};
    const next: Record<string, Style> = {};
    for (const [r, c] of cellsIn(sel)) {
      const a = addr(r, c);
      prev[a] = null;
      if (sheet.styles[a]) restore[a] = sheet.styles[a];
      next[a] = style;
    }
    const back: Op[] = [{ op: "style", sheet: sheet.id, cells: prev }];
    if (Object.keys(restore).length) back.push({ op: "style", sheet: sheet.id, cells: restore });
    send([{ op: "style", sheet: sheet.id, cells: next }], {}, back);
  }

  /** Different style changes per cell (borders), undone together. */
  function setStylesByCell(cells: Record<string, Style>) {
    if (!sheet || !Object.keys(cells).length) return;
    const prev: Record<string, Style | null> = {};
    const restore: Record<string, Style> = {};
    for (const a of Object.keys(cells)) {
      prev[a] = null;
      if (sheet.styles[a]) restore[a] = sheet.styles[a];
    }
    const back: Op[] = [{ op: "style", sheet: sheet.id, cells: prev }];
    if (Object.keys(restore).length) back.push({ op: "style", sheet: sheet.id, cells: restore });
    send([{ op: "style", sheet: sheet.id, cells }], {}, back);
  }

  function openColor(e: React.MouseEvent, key: "bg" | "color") {
    const b = e.currentTarget.getBoundingClientRect();
    setColorOpen({ x: b.left, y: b.bottom + 4, key });
  }

  async function customFormat() {
    const current = sheet?.styles[addr(focus[0], focus[1])];
    const fmt = await promptDialog({
      title: "Custom number format",
      text: 'An Excel pattern, like #,##0.00 · 0.0% · 0.0 "kg" · d mmm yyyy · h:mm AM/PM · #,##0;(#,##0). Put words in quotes.',
      label: "Pattern",
      value: current?.nf === "custom" ? current.fmt : "#,##0.00",
      ok: "Apply",
    });
    if (fmt && fmt.trim()) setStyles({ nf: "custom", fmt: fmt.trim() });
  }

  function undoRedo(which: "undo" | "redo") {
    const h = history.current;
    const change = (which === "undo" ? h.undo : h.redo).pop();
    if (!change) return;
    (which === "undo" ? h.redo : h.undo).push(change);
    send(which === "undo" ? change.backward : change.forward);
  }

  function startEdit(text?: string, from: "cell" | "bar" = "cell") {
    const [r, c] = focus;
    setEditing({ r, c, text: text ?? rawAt(r, c), from });
  }

  function commit(move: Pos | null = [1, 0]) {
    const e = editingRef.current;
    if (!e) return;
    setEditing(null);
    if (e.text !== rawAt(e.r, e.c)) setCells({ [addr(e.r, e.c)]: e.text });
    if (move) moveTo([move[0] ? stepRow(e.r, move[0]) : e.r, e.c + move[1]]);
    gridEl.current?.focus();
  }

  function cancel() {
    setEditing(null);
    gridEl.current?.focus();
  }

  function moveTo(p: Pos, extend = false) {
    if (!sheet) return;
    let r = Math.max(0, Math.min(sheet.rows - 1, p[0]));
    let c = Math.max(0, Math.min(sheet.cols - 1, p[1]));
    const m = !extend && merges.covered.get(addr(r, c));
    if (m) [r, c] = [m.top, m.left];
    setFocus([r, c]);
    if (!extend) setAnchor([r, c]);
    reveal(r, c);
  }

  /** The row ``steps`` displayed rows away (hidden rows are skipped). */
  function stepRow(r: number, steps: number) {
    const i = Math.max(0, Math.min(order.length - 1, posOf(r) + steps));
    return order[i] ?? r;
  }

  function arrow(dr: number, dc: number, far: boolean, extend: boolean) {
    const [r, c] = focus;
    const m = merges.anchors.get(addr(r, c));
    if (far) return moveTo([dr ? order[dr > 0 ? order.length - 1 : 0] : r, dc ? (dc > 0 ? (sheet?.cols ?? 1) - 1 : 0) : c], extend);
    const fromR = m && dr > 0 ? m.bottom : r;
    const fromC = m && dc > 0 ? m.right : c;
    moveTo([dr ? stepRow(fromR, dr) : r, fromC + dc], extend);
  }

  const widthOf = useCallback(
    (c: number) => {
      const name = colName(c);
      if (dragWidth?.col === name) return dragWidth.px;
      return sheet?.widths[name] ?? DEFAULT_W;
    },
    [sheet, dragWidth],
  );

  function reveal(r: number, c: number) {
    const el = scroller.current;
    if (!el) return;
    if (r >= frozenRows) {
      const top = rowTop(r);
      const stuck = ROW_H * (1 + frozenRows);
      if (top - stuck < el.scrollTop) el.scrollTop = top - stuck;
      else if (top + ROW_H > el.scrollTop + el.clientHeight) el.scrollTop = top + ROW_H - el.clientHeight + 2;
    }
    if (c >= frozenCols) {
      const left = colStarts[c] ?? HEAD_W;
      const stuck = colStarts[frozenCols] ?? HEAD_W;
      const w = widthOf(c);
      if (left - stuck < el.scrollLeft) el.scrollLeft = left - stuck;
      else if (left + w > el.scrollLeft + el.clientWidth) el.scrollLeft = left + w - el.clientWidth + 2;
    }
  }


  function onGridKey(e: React.KeyboardEvent) {
    if (editing || !sheet) return;
    const mod = e.ctrlKey || e.metaKey;
    const [r, c] = focus;
    const k = e.key;
    if (mod && k.toLowerCase() === "z") {
      e.preventDefault();
      undoRedo(e.shiftKey ? "redo" : "undo");
    } else if (mod && k.toLowerCase() === "y") {
      e.preventDefault();
      undoRedo("redo");
    } else if (mod && k.toLowerCase() === "b") {
      e.preventDefault();
      setStyles({ b: !sheet.styles[addr(r, c)]?.b });
    } else if (mod && k.toLowerCase() === "i") {
      e.preventDefault();
      setStyles({ i: !sheet.styles[addr(r, c)]?.i });
    } else if (mod && k.toLowerCase() === "a") {
      e.preventDefault();
      setAnchor([0, 0]);
      setFocus([sheet.rows - 1, sheet.cols - 1]);
    } else if (e.altKey && k === "ArrowDown" && ruleAt(sheet, r, c)?.type === "list") {
      e.preventDefault();
      const el = gridEl.current?.querySelector<HTMLElement>(".grid-cell.focus");
      const b = el?.getBoundingClientRect();
      setPick({ x: b?.left ?? 100, y: (b?.bottom ?? 100) + 2, r, c });
    } else if (k.startsWith("Arrow")) {
      e.preventDefault();
      const d: Record<string, Pos> = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
      arrow(d[k][0], d[k][1], mod, e.shiftKey);
    } else if (k === "Enter") {
      e.preventDefault();
      if (e.shiftKey) moveTo([stepRow(r, -1), c]);
      else startEdit();
    } else if (k === "Tab") {
      e.preventDefault();
      arrow(0, e.shiftKey ? -1 : 1, false, false);
    } else if (k === "F2") {
      e.preventDefault();
      startEdit();
    } else if (k === "Delete" || k === "Backspace") {
      e.preventDefault();
      const cells: Record<string, null> = {};
      for (const [rr, cc] of cellsIn(sel)) if (sheet.cells[addr(rr, cc)] !== undefined) cells[addr(rr, cc)] = null;
      setCells(cells);
    } else if (k === "PageDown" || k === "PageUp") {
      e.preventDefault();
      const page = Math.max(1, Math.floor((scroller.current?.clientHeight ?? 600) / ROW_H) - 2);
      moveTo([stepRow(r, k === "PageDown" ? page : -page), c], e.shiftKey);
    } else if (k === "Home") {
      e.preventDefault();
      moveTo([mod ? 0 : r, 0], e.shiftKey);
    } else if (k.length === 1 && !mod && !e.altKey) {
      e.preventDefault();
      startEdit(k);
    }
  }

  function onEditKey(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Enter") {
      e.preventDefault();
      commit(e.shiftKey ? [-1, 0] : [1, 0]);
    } else if (e.key === "Tab") {
      e.preventDefault();
      commit([0, e.shiftKey ? -1 : 1]);
    } else if (e.key === "Escape") {
      e.preventDefault();
      cancel();
    } else if (editing?.from === "cell" && !editing.text.startsWith("=") && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
      e.preventDefault();
      commit(e.key === "ArrowUp" ? [-1, 0] : [1, 0]);
    }
  }


  function onCopy(e: React.ClipboardEvent, cut = false) {
    if (editing || !sheet) return;
    e.preventDefault();
    const raw: string[][] = [];
    const shown: string[][] = [];
    for (let r = sel.top; r <= sel.bottom; r++) {
      const rr: string[] = [];
      const ss: string[] = [];
      for (let c = sel.left; c <= sel.right; c++) {
        const a = addr(r, c);
        rr.push(sheet.cells[a] ?? "");
        ss.push(display(values[a], sheet.styles[a]?.nf, sheet.styles[a]?.fmt));
      }
      raw.push(rr);
      shown.push(ss);
    }
    const text = toTsv(shown);
    e.clipboardData.setData("text/plain", text);
    clip.current = { text, rows: raw, origin: [sel.top, sel.left] };
    if (cut) {
      const cells: Record<string, null> = {};
      for (const [r, c] of cellsIn(sel)) if (sheet.cells[addr(r, c)] !== undefined) cells[addr(r, c)] = null;
      setCells(cells);
    }
  }

  function onPaste(e: React.ClipboardEvent) {
    if (editing || !sheet) return;
    e.preventDefault();
    const text = e.clipboardData.getData("text/plain");
    if (!text) return;
    const ours = clip.current && clip.current.text.replace(/\r/g, "") === text.replace(/\r/g, "").replace(/\n$/, "") ? clip.current : null;
    const rows = ours ? ours.rows : parseTsv(text);
    const cells: Record<string, string | null> = {};
    const single = rows.length === 1 && rows[0].length === 1;
    const target = single ? sel : { top: sel.top, left: sel.left, bottom: sel.top + rows.length - 1, right: sel.left + Math.max(...rows.map((r) => r.length)) - 1 };
    for (const [r, c] of cellsIn(target)) {
      const src = single ? rows[0][0] : rows[r - target.top]?.[c - target.left];
      if (src === undefined) continue;
      const from: Pos = ours ? [ours.origin[0] + (single ? 0 : r - target.top), ours.origin[1] + (single ? 0 : c - target.left)] : [r, c];
      cells[addr(r, c)] = ours ? shiftFormula(src, r - from[0], c - from[1]) : src;
    }
    if (target.bottom >= sheet.rows || target.right >= sheet.cols) {
      send([{ op: "grow", sheet: sheet.id, rows: target.bottom + 1, cols: target.right + 1 }]);
    }
    setCells(cells);
    setAnchor([target.top, target.left]);
    setFocus([target.bottom, target.right]);
  }


  function onCellDown(e: React.MouseEvent, r: number, c: number) {
    if (e.button !== 0) return;
    const ed = editingRef.current;
    if (ed && ed.text.startsWith("=") && (ed.r !== r || ed.c !== c)) {
      e.preventDefault();
      setEditing({ ...ed, text: ed.text + addr(r, c) });
      return;
    }
    if (ed) commit(null);
    const m = merges.covered.get(addr(r, c)) ?? merges.anchors.get(addr(r, c));
    if (e.shiftKey) setFocus([r, c]);
    else if (m) {
      setAnchor([m.top, m.left]);
      setFocus([m.bottom, m.right]);
    } else {
      setAnchor([r, c]);
      setFocus([r, c]);
    }
    selecting.current = true;
    e.preventDefault();
    gridEl.current?.focus();
  }

  useEffect(() => {
    const up = () => (selecting.current = false);
    addEventListener("mouseup", up);
    return () => removeEventListener("mouseup", up);
  }, []);

  function startResize(e: React.MouseEvent, c: number) {
    e.preventDefault();
    e.stopPropagation();
    if (!sheet) return;
    const col = colName(c);
    const startX = e.clientX;
    const startW = sheet.widths[col] ?? DEFAULT_W;
    let px = startW;
    const move = (ev: MouseEvent) => {
      px = Math.max(30, Math.min(800, startW + ev.clientX - startX));
      setDragWidth({ col, px });
    };
    const up = () => {
      removeEventListener("mousemove", move);
      removeEventListener("mouseup", up);
      setDragWidth(null);
      if (px !== startW) send([{ op: "width", sheet: sheet.id, col, px }]);
    };
    addEventListener("mousemove", move);
    addEventListener("mouseup", up);
  }


  function usedRect(): Rect | null {
    let rect: Rect | null = null;
    for (const a of Object.keys(sheet?.cells ?? {})) {
      const p = /^([A-Z]+)(\d+)$/.exec(a);
      if (!p) continue;
      const r = Number(p[2]) - 1;
      const c = p[1].split("").reduce((n, ch) => n * 26 + ch.charCodeAt(0) - 64, 0) - 1;
      rect = rect ? { top: Math.min(rect.top, r), left: Math.min(rect.left, c), bottom: Math.max(rect.bottom, r), right: Math.max(rect.right, c) } : { top: r, left: c, bottom: r, right: c };
    }
    return rect;
  }

  /** What sorting by a column covers: the filter's range, a selection of rows, or the data. */
  function sortTarget(): { range: string; header: boolean } | null {
    if (sheet?.filter) return { range: sheet.filter.range, header: true };
    if (sel.bottom > sel.top) return { range: rectName(sel), header: false };
    const used = usedRect();
    if (!used) return null;
    const headerText = Array.from({ length: used.right - used.left + 1 }, (_, i) => values[addr(used.top, used.left + i)]).every((v) => v === undefined || v === null || typeof v === "string");
    return { range: rectName(used), header: headerText && used.bottom > used.top };
  }

  function sortBy(col: number, desc: boolean) {
    const t = sortTarget();
    if (!sheet || !t) return;
    send([{ op: "sort", sheet: sheet.id, range: t.range, header: t.header, by: [{ col: colName(col), desc }] }]);
  }

  function shape(op: "insert_rows" | "delete_rows" | "insert_cols" | "delete_cols", at: number, count: number) {
    if (sheet) send([{ op, sheet: sheet.id, at, count }]);
  }

  function toggleFilter() {
    if (!sheet) return;
    if (sheet.filter) return send([{ op: "clear_filter", sheet: sheet.id }]);
    const rng = sel.bottom > sel.top ? sel : usedRect();
    if (rng) send([{ op: "set_filter", sheet: sheet.id, range: rectName(rng), criteria: {} }]);
  }

  function setCriterion(letter: string, c: Criterion | null) {
    if (!sheet?.filter) return;
    const criteria = { ...sheet.filter.criteria };
    if (c) criteria[letter] = c;
    else delete criteria[letter];
    send([{ op: "set_filter", sheet: sheet.id, range: sheet.filter.range, criteria }]);
  }

  function toggleMerge() {
    if (!sheet) return;
    const inside = sheet.merges.some((m) => {
      const r = parseRange(m);
      return r && !(r.bottom < sel.top || sel.bottom < r.top || r.right < sel.left || sel.right < r.left);
    });
    if (inside) send([{ op: "unmerge", sheet: sheet.id, range: rectName(sel) }]);
    else if (sel.bottom > sel.top || sel.right > sel.left) send([{ op: "merge", sheet: sheet.id, range: rectName(sel) }]);
  }

  function freeze(rows: number, cols: number) {
    if (sheet) send([{ op: "freeze", sheet: sheet.id, rows, cols }]);
  }

  function updateChart(id: string, chart: Partial<Chart>) {
    if (sheet) send([{ op: "update_chart", sheet: sheet.id, id, chart }]);
  }

  function cellMenu(e: React.MouseEvent, r: number, c: number) {
    e.preventDefault();
    if (!sheet) return;
    if (!(r >= sel.top && r <= sel.bottom && c >= sel.left && c <= sel.right)) {
      setAnchor([r, c]);
      setFocus([r, c]);
    }
    const s = r >= sel.top && r <= sel.bottom && c >= sel.left && c <= sel.right ? sel : { top: r, left: c, bottom: r, right: c };
    const nRows = s.bottom - s.top + 1;
    const nCols = s.right - s.left + 1;
    const formula = (sheet.cells[addr(r, c)] ?? "").startsWith("=");
    setMenu({
      x: e.clientX,
      y: e.clientY,
      items: [
        { label: `Insert ${nRows > 1 ? `${nRows} rows` : "row"} above`, run: () => shape("insert_rows", s.top, nRows) },
        { label: `Insert ${nRows > 1 ? `${nRows} rows` : "row"} below`, run: () => shape("insert_rows", s.bottom + 1, nRows) },
        { label: `Insert ${nCols > 1 ? `${nCols} columns` : "column"} left`, run: () => shape("insert_cols", s.left, nCols) },
        { label: `Insert ${nCols > 1 ? `${nCols} columns` : "column"} right`, run: () => shape("insert_cols", s.right + 1, nCols) },
        { label: `Delete ${nRows > 1 ? `rows ${s.top + 1}-${s.bottom + 1}` : `row ${s.top + 1}`}`, run: () => shape("delete_rows", s.top, nRows), danger: true },
        { label: `Delete ${nCols > 1 ? `columns ${colName(s.left)}-${colName(s.right)}` : `column ${colName(s.left)}`}`, run: () => shape("delete_cols", s.left, nCols), danger: true },
        "sep",
        { label: `Sort A → Z by column ${colName(c)}`, run: () => sortBy(c, false) },
        { label: `Sort Z → A by column ${colName(c)}`, run: () => sortBy(c, true) },
        { label: sheet.filter ? "Remove filter" : "Create a filter", run: toggleFilter },
        "sep",
        { label: merges.anchors.has(addr(s.top, s.left)) || merges.covered.has(addr(r, c)) ? "Unmerge cells" : "Merge cells", run: toggleMerge, disabled: nRows * nCols < 2 && !merges.anchors.has(addr(r, c)) && !merges.covered.has(addr(r, c)) },
        { label: `Freeze up to ${addr(r, c)}`, run: () => freeze(r, c), disabled: r === 0 && c === 0 },
        { label: "Unfreeze", run: () => freeze(0, 0), disabled: !frozenRows && !frozenCols },
        "sep",
        { label: "Insert chart…", run: () => setDialog("chart") },
        { label: "Conditional formatting…", run: () => setDialog("cf") },
        ...(aiOn ? [{ label: formula ? `Explain ${addr(r, c)} with AI` : "Ask AI about this…", run: () => setAiOpen(true) }] : []),
      ],
    });
  }

  function rowMenu(e: React.MouseEvent, r: number) {
    e.preventDefault();
    const rows = r >= sel.top && r <= sel.bottom && sel.left === 0 ? sel.bottom - sel.top + 1 : 1;
    const top = rows > 1 ? sel.top : r;
    setMenu({
      x: e.clientX,
      y: e.clientY,
      items: [
        { label: "Insert row above", run: () => shape("insert_rows", top, rows) },
        { label: "Insert row below", run: () => shape("insert_rows", top + rows, rows) },
        { label: rows > 1 ? `Delete rows ${top + 1}-${top + rows}` : `Delete row ${r + 1}`, run: () => shape("delete_rows", top, rows), danger: true },
        "sep",
        { label: `Freeze rows 1-${r + 1}`, run: () => freeze(r + 1, frozenCols) },
        { label: "Unfreeze rows", run: () => freeze(0, frozenCols), disabled: !frozenRows },
      ],
    });
  }

  function colMenu(e: React.MouseEvent, c: number) {
    e.preventDefault();
    const n = c >= sel.left && c <= sel.right && sel.top === 0 ? sel.right - sel.left + 1 : 1;
    const left = n > 1 ? sel.left : c;
    setMenu({
      x: e.clientX,
      y: e.clientY,
      items: [
        { label: "Insert column left", run: () => shape("insert_cols", left, n) },
        { label: "Insert column right", run: () => shape("insert_cols", left + n, n) },
        { label: n > 1 ? `Delete columns ${colName(left)}-${colName(left + n - 1)}` : `Delete column ${colName(c)}`, run: () => shape("delete_cols", left, n), danger: true },
        "sep",
        { label: "Sort A → Z", run: () => sortBy(c, false) },
        { label: "Sort Z → A", run: () => sortBy(c, true) },
        "sep",
        { label: `Freeze columns A-${colName(c)}`, run: () => freeze(frozenRows, c + 1) },
        { label: "Unfreeze columns", run: () => freeze(frozenRows, 0), disabled: !frozenCols },
      ],
    });
  }


  function addSheet() {
    if (!wb) return;
    let n = wb.data.sheets.length + 1;
    while (wb.data.sheets.some((s) => s.name.toLowerCase() === `sheet${n}`)) n++;
    const newId = Math.random().toString(36).slice(2, 10);
    send([{ op: "add_sheet", name: `Sheet${n}`, id: newId }]);
    queue.current = queue.current.then(() => setSheetId(newId));
  }

  async function renameSheet(s: Sheet) {
    const name = await promptDialog({ title: "Rename the sheet", label: "Sheet name", value: s.name, ok: "Rename" });
    if (name && name.trim() && name.trim() !== s.name) send([{ op: "rename_sheet", sheet: s.id, name: name.trim() }]);
  }

  async function deleteSheet(s: Sheet) {
    if (!wb || wb.data.sheets.length < 2) return;
    if (!(await confirmDialog({ title: `Delete the sheet "${s.name}"?`, text: "It stays in the workbook's History.", ok: "Delete", danger: true }))) return;
    const other = wb.data.sheets.find((x) => x.id !== s.id)!;
    setSheetId(other.id);
    send([{ op: "delete_sheet", sheet: s.id }]);
  }


  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const update = () => setView({ top: el.scrollTop, height: el.clientHeight });
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [wb !== null]);

  useEffect(() => {
    if (editing?.from === "cell") cellInput.current?.focus();
  }, [editing?.from, editing?.r, editing?.c]);

  const cols = useMemo(() => Array.from({ length: sheet?.cols ?? 0 }, (_, c) => c), [sheet?.cols]);

  const colStarts = useMemo(() => {
    const out = [HEAD_W];
    for (let c = 0; c < (sheet?.cols ?? 0); c++) out.push(out[c] + widthOf(c));
    return out;
  }, [sheet?.cols, widthOf]);

  const frozenRows = Math.min(sheet?.freeze?.rows ?? 0, sheet?.rows ?? 0);
  const frozenCols = Math.min(sheet?.freeze?.cols ?? 0, sheet?.cols ?? 0);
  const filterRect = sheet?.filter ? parseRange(sheet.filter.range) : null;
  const { order, pos } = useMemo(() => {
    const n = sheet?.rows ?? 0;
    const crit = sheet?.filter?.criteria ?? {};
    const active = !!filterRect && Object.keys(crit).length > 0;
    const out: number[] = [];
    for (let r = 0; r < n; r++) {
      if (r >= frozenRows && active && r > filterRect!.top && r <= filterRect!.bottom && !rowPasses(values, r, crit)) continue;
      out.push(r);
    }
    const p = new Map<number, number>();
    out.forEach((r, i) => p.set(r, i));
    return { order: out, pos: p };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sheet?.rows, sheet?.filter, frozenRows, values]);

  /** A row's display index; a hidden row counts as the next row shown. */
  const posOf = useCallback(
    (r: number) => {
      const i = pos.get(r);
      if (i !== undefined) return i;
      let lo = 0;
      let hi = order.length;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (order[mid] < r) lo = mid + 1;
        else hi = mid;
      }
      return lo;
    },
    [pos, order],
  );
  const rowTop = useCallback((r: number) => ROW_H * (1 + posOf(r)), [posOf]);
  const cellAt = useCallback(
    (x: number, y: number): Pos => {
      let c = 0;
      while (c < colStarts.length - 2 && colStarts[c + 1] <= x) c++;
      const i = Math.max(0, Math.min(order.length - 1, Math.floor(y / ROW_H) - 1));
      return [order[i] ?? 0, c];
    },
    [colStarts, order],
  );

  const merges = useMemo(() => {
    const anchors = new Map<string, Rect>();
    const covered = new Map<string, Rect>();
    for (const m of sheet?.merges ?? []) {
      const rng = parseRange(m);
      if (!rng) continue;
      anchors.set(addr(rng.top, rng.left), rng);
      for (const [r, c] of cellsIn(rng)) if (r !== rng.top || c !== rng.left) covered.set(addr(r, c), rng);
    }
    return { anchors, covered };
  }, [sheet?.merges]);

  const looks = useMemo(() => (sheet ? cfLooks(sheet, values) : {}), [sheet, values]);

  const valueAt = useCallback(
    (name: string, a: string): Value | undefined => {
      const s = wb?.data.sheets.find((x) => x.name.toLowerCase() === name.toLowerCase());
      return s ? wb?.values[s.id]?.[a] : undefined;
    },
    [wb],
  );
  const itemsOf = useCallback((rule: ValidationRule) => (sheet ? listItems(rule, sheet.name, valueAt) : []), [sheet, valueAt]);
  const invalid = useMemo(() => {
    const out = new Map<string, string>();
    if (!sheet?.validation?.length) return out;
    const items = new Map(sheet.validation.map((r) => [r.id, itemsOf(r)]));
    for (const [a, raw] of Object.entries(sheet.cells)) {
      const p = parseRange(a);
      const rule = p && ruleAt(sheet, p.top, p.left);
      if (rule && breaks(rule, values[a], raw, items.get(rule.id) ?? [])) out.set(a, rule.message || `This cell takes ${describeRule(rule, items.get(rule.id) ?? [])}.`);
    }
    return out;
  }, [sheet, values, itemsOf]);

  if (!wb || !sheet) return <div className="page muted">Loading…</div>;

  const body = order.length - frozenRows;
  const first = Math.max(0, Math.floor(view.top / ROW_H) - OVERSCAN);
  const last = Math.min(body - 1, Math.ceil((view.top + view.height) / ROW_H) + OVERSCAN);
  const focusAddr = addr(focus[0], focus[1]);
  const focusStyle = sheet.styles[focusAddr] ?? {};
  const barText = editing ? editing.text : rawAt(focus[0], focus[1]);
  const totalW = colStarts[colStarts.length - 1] ?? HEAD_W;
  const filterTop = filterRect?.top;

  const renderRow = (r: number, stickTop?: number) => (
    <div key={r} className={`grid-row ${stickTop !== undefined ? "frozen-row" : ""}`} style={{ height: ROW_H, ...(stickTop !== undefined ? { position: "sticky", top: stickTop, zIndex: 3 } : {}) }}>
      <div
        className={`grid-rowhead ${r >= sel.top && r <= sel.bottom ? "on" : ""}`}
        style={{ width: HEAD_W }}
        onContextMenu={(e) => rowMenu(e, r)}
        onMouseDown={(e) => {
          if (e.button !== 0) return;
          if (e.shiftKey) setFocus([r, sheet.cols - 1]);
          else {
            setAnchor([r, 0]);
            setFocus([r, sheet.cols - 1]);
          }
          e.preventDefault();
          gridEl.current?.focus();
        }}
      >
        {r + 1}
      </div>
      {cols.map((c) => {
        const a = addr(r, c);
        const v = values[a];
        const st = sheet.styles[a];
        const look = looks[a];
        const inSel = r >= sel.top && r <= sel.bottom && c >= sel.left && c <= sel.right;
        const isFocus = r === focus[0] && c === focus[1];
        const isEditing = editing?.from === "cell" && editing.r === r && editing.c === c;
        const merged = merges.anchors.get(a);
        const covered = merges.covered.has(a);
        const frozen = c < frozenCols;
        const filterHead = filterRect && r === filterTop && c >= filterRect.left && c <= filterRect.right;
        const active = filterHead && sheet.filter?.criteria[colName(c)];
        const fill = look?.bg ?? st?.bg ?? undefined;
        const cellStyle: React.CSSProperties = {
          textAlign: alignOf(v, st),
          fontWeight: st?.b || look?.b ? 700 : undefined,
          fontStyle: st?.i ? "italic" : undefined,
          background: fill ? (inSel ? `color-mix(in srgb, var(--cyan) 22%, ${fill})` : fill) : undefined,
          color: look?.color ?? st?.color ?? (fill ? inkOn(fill) : undefined),
        };
        const lines = borderCss(st);
        const wrong = invalid.get(a);
        const listRule = isFocus && !isEditing && !viewOnly.current ? ruleAt(sheet, r, c) : null;
        const content = isEditing ? (
          <input
            ref={cellInput}
            className="cell-input"
            value={editing.text}
            onChange={(e) => setEditing({ ...editing, text: e.target.value })}
            onKeyDown={onEditKey}
            onBlur={() => editingRef.current?.from === "cell" && commit(null)}
          />
        ) : (
          display(v, st?.nf, st?.fmt)
        );
        return (
          <div
            key={c}
            className={`grid-cell ${inSel ? "sel" : ""} ${isFocus ? "focus" : ""} ${isError(v) ? "err" : ""} ${covered ? "covered" : ""} ${merged ? "merge-anchor" : ""} ${frozen ? "frozen-col" : ""}`}
            style={{
              width: widthOf(c),
              ...(merged ? {} : cellStyle),
              ...(frozen ? { position: "sticky", left: colStarts[c], zIndex: merged ? 3 : 2 } : merged ? { zIndex: 1 } : {}),
            }}
            onMouseDown={(e) => onCellDown(e, r, c)}
            onMouseEnter={() => selecting.current && setFocus([r, c])}
            onDoubleClick={() => startEdit()}
            onContextMenu={(e) => cellMenu(e, r, c)}
            title={isError(v) ? errorHelp(String(v)) : wrong}
          >
            {lines && <span className="cell-lines" style={lines} />}
            {wrong && <span className="cell-wrong" aria-label={wrong} />}
            {listRule?.type === "list" && (
              <button
                className="pick-btn"
                aria-label="Pick from the list"
                onMouseDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  const b = (e.currentTarget.parentElement as HTMLElement).getBoundingClientRect();
                  setPick({ x: b.left, y: b.bottom + 2, r, c });
                }}
              >
                <Icon name="chevronDown" size={12} />
              </button>
            )}
            {merged ? (
              <div
                className={`merge-box ${inSel ? "sel" : ""} ${isFocus ? "focus" : ""}`}
                style={{ ...cellStyle, width: colStarts[merged.right + 1] - colStarts[merged.left], height: rowTop(merged.bottom) + ROW_H - rowTop(merged.top) }}
              >
                {content}
              </div>
            ) : covered ? null : (
              content
            )}
            {filterHead && (
              <button
                className={`filter-btn ${active ? "on" : ""}`}
                aria-label={`Filter column ${colName(c)}`}
                onMouseDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  const b = (e.currentTarget as HTMLElement).getBoundingClientRect();
                  setFilterOpen({ x: b.left, y: b.bottom + 2, letter: colName(c) });
                }}
              >
                <Icon name="chevronDown" size={12} />
              </button>
            )}
          </div>
        );
      })}
    </div>
  );

  let count = 0;
  let sum = 0;
  let numbers = 0;
  if ((sel.bottom - sel.top + 1) * (sel.right - sel.left + 1) > 1) {
    for (const [r, c] of cellsIn(sel)) {
      const v = values[addr(r, c)];
      if (v === undefined || v === null || v === "") continue;
      count++;
      if (typeof v === "number") {
        sum += v;
        numbers++;
      }
    }
  }

  const tool = (icon: IconName | null, label: string, run: () => void, active = false, text?: string, cls = "") => (
    <button type="button" className={`tool ${active ? "on" : ""} ${cls}`} title={label} aria-label={label} aria-pressed={active} onMouseDown={(e) => e.preventDefault()} onClick={run}>
      {icon ? <Icon name={icon} /> : text}
    </button>
  );

  return (
    <div className="grid-page">
      <header className="editor-head">
        <button className="link" onClick={() => go({ view: "workbooks" })} title="All workbooks">
          <Icon name="sheet" /> Workbooks
        </button>
        <input
          className="doc-title-input"
          value={title}
          aria-label="Title"
          onChange={(e) => setTitle(e.target.value)}
          onBlur={() => title.trim() && title !== wb.title && send([], { title: title.trim() })}
          onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()}
        />
        <span className={`save-status ${status}`} aria-live="polite">
          {status === "saving" ? "Saving…" : status === "error" ? "Not saved" : `Saved · ${whoDid(wb.updated_by)} ${ago(wb.updated_at)}`}
        </span>
        <span className="head-actions">
          {wb.role === "viewer" && <span className="chip-view">View only</span>}
          {accounts && <ShareButton api={api} id={id} noun="workbook" appName="Sheets" onError={onError} onRole={(role) => setWb((w) => (w ? { ...w, role: role as Workbook["role"] } : w))} />}
          <ExportMenu api={api} id={id} sheet={sheet.name} onError={onError} />
          <button className={`secondary ${panel ? "active" : ""}`} onClick={() => setPanel((p) => !p)} title="Version history">
            <Icon name="history" /> History
          </button>
        </span>
      </header>
      {notice && <div className="banner-row info-row">{notice}</div>}

      <div className="toolbar" role="toolbar" aria-label="Formatting">
        <span className="tool-group">
          {tool("undo", "Undo (Ctrl+Z)", () => undoRedo("undo"))}
          {tool("redo", "Redo (Ctrl+Y)", () => undoRedo("redo"))}
        </span>
        <span className="tool-group">
          {tool(null, "Bold (Ctrl+B)", () => setStyles({ b: !focusStyle.b }), !!focusStyle.b, "B", "t-bold")}
          {tool(null, "Italic (Ctrl+I)", () => setStyles({ i: !focusStyle.i }), !!focusStyle.i, "I", "t-italic")}
        </span>
        <span className="tool-group">
          <button type="button" className="tool wide swatch-tool" title="Fill color" aria-label="Fill color" onMouseDown={(e) => e.preventDefault()} onClick={(e) => openColor(e, "bg")}>
            Fill<span className="swatch-bar" style={{ background: focusStyle.bg ?? "transparent" }} />
          </button>
          <button type="button" className="tool wide swatch-tool" title="Text color" aria-label="Text color" onMouseDown={(e) => e.preventDefault()} onClick={(e) => openColor(e, "color")}>
            A<span className="swatch-bar" style={{ background: focusStyle.color ?? "currentColor" }} />
          </button>
          <select
            aria-label="Borders"
            title="Borders"
            value=""
            onChange={(e) => {
              if (e.target.value && sheet) setStylesByCell(borderStyles(sel, e.target.value));
              gridEl.current?.focus();
            }}
          >
            <option value="">Borders</option>
            {BORDER_PLACES.map(([v, label]) => (
              <option key={v} value={v}>
                {label}
              </option>
            ))}
          </select>
        </span>
        <span className="tool-group">
          {tool("alignLeft", "Align left", () => setStyles({ align: "left" }), focusStyle.align === "left")}
          {tool("alignCenter", "Center", () => setStyles({ align: "center" }), focusStyle.align === "center")}
          {tool("alignRight", "Align right", () => setStyles({ align: "right" }), focusStyle.align === "right")}
        </span>
        <span className="tool-group">
          {tool(null, "Merge or unmerge the selection", toggleMerge, merges.anchors.has(addr(sel.top, sel.left)), "Merge", "wide")}
          {tool(null, sheet.filter ? "Remove the filter" : "Filter the selection or the data", toggleFilter, !!sheet.filter, "Filter", "wide")}
          {tool(null, `Sort A → Z by column ${colName(focus[1])}`, () => sortBy(focus[1], false), false, "A→Z", "wide")}
          {tool(null, "Conditional formatting", () => setDialog("cf"), false, "Rules", "wide")}
          {tool(null, "Limit what cells take: dropdown lists, numbers, dates", () => setDialog("dv"), false, "Validate", "wide")}
          {chartsOn && tool(null, "Insert a chart from the selection", () => setDialog("chart"), false, "Chart", "wide")}
        </span>
        <select
          aria-label="Freeze"
          title="Freeze rows and columns"
          value={frozenRows || frozenCols ? "custom" : "none"}
          onChange={(e) => {
            const v = e.target.value;
            if (v === "none") freeze(0, 0);
            else if (v === "row") freeze(1, frozenCols);
            else if (v === "col") freeze(frozenRows, 1);
            else if (v === "here") freeze(focus[0], focus[1]);
            gridEl.current?.focus();
          }}
        >
          <option value="none">No freeze</option>
          <option value="row">Freeze row 1</option>
          <option value="col">Freeze column A</option>
          <option value="here">Freeze up to {addr(focus[0], focus[1])}</option>
          {(frozenRows > 0 || frozenCols > 0) && (
            <option value="custom" disabled>
              Frozen: {frozenRows} row(s), {frozenCols} col(s)
            </option>
          )}
        </select>
        {aiOn && (
          <button className={`secondary ai-toggle ${aiOpen ? "active" : ""}`} onClick={() => setAiOpen((o) => !o)} title="Ask AI, explain a formula, fill a column">
            AI
          </button>
        )}
        <select
          aria-label="Number format"
          value={focusStyle.nf ?? "general"}
          title={focusStyle.nf === "custom" ? focusStyle.fmt : undefined}
          onChange={(e) => {
            const nf = e.target.value as NumberFormat;
            if (nf === "custom") void customFormat();
            else setStyles({ nf });
            gridEl.current?.focus();
          }}
        >
          {FORMATS.map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </select>
      </div>

      <div className="formula-bar">
        <span className="cell-name">{rectName(sel)}</span>
        <span className="fx">fx</span>
        <input
          aria-label="Cell contents"
          value={barText}
          onFocus={() => !editing && startEdit(undefined, "bar")}
          onChange={(e) => setEditing((ed) => (ed ? { ...ed, text: e.target.value } : { r: focus[0], c: focus[1], text: e.target.value, from: "bar" }))}
          onKeyDown={onEditKey}
          onBlur={() => editingRef.current?.from === "bar" && commit(null)}
        />
      </div>

      <div className="editor-body">
        <div
          className="grid-scroll"
          ref={scroller}
          onScroll={(e) => setView({ top: e.currentTarget.scrollTop, height: e.currentTarget.clientHeight })}
        >
          <div
            className="grid"
            ref={gridEl}
            tabIndex={0}
            role="grid"
            aria-label={`Sheet ${sheet.name}`}
            style={{ width: totalW }}
            onKeyDown={onGridKey}
            onCopy={(e) => onCopy(e)}
            onCut={(e) => onCopy(e, true)}
            onPaste={onPaste}
          >
            <div className="grid-row grid-head" style={{ height: ROW_H }}>
              <div className="grid-corner" style={{ width: HEAD_W }} onMouseDown={() => (setAnchor([0, 0]), setFocus([sheet.rows - 1, sheet.cols - 1]))} />
              {cols.map((c) => (
                <div
                  key={c}
                  className={`grid-colhead ${c >= sel.left && c <= sel.right ? "on" : ""}`}
                  style={{ width: widthOf(c), ...(c < frozenCols ? { position: "sticky", left: colStarts[c], zIndex: 5 } : {}) }}
                  onContextMenu={(e) => colMenu(e, c)}
                  onMouseDown={(e) => {
                    if (e.button !== 0) return;
                    if (e.shiftKey) setFocus([sheet.rows - 1, c]);
                    else {
                      setAnchor([0, c]);
                      setFocus([sheet.rows - 1, c]);
                    }
                    e.preventDefault();
                    gridEl.current?.focus();
                  }}
                >
                  {colName(c)}
                  <span className="col-resize" onMouseDown={(e) => startResize(e, c)} />
                </div>
              ))}
            </div>
            {order.slice(0, frozenRows).map((r, i) => renderRow(r, ROW_H * (1 + i)))}
            <div style={{ height: first * ROW_H }} />
            {order.slice(frozenRows + first, frozenRows + last + 1).map((r) => renderRow(r))}
            <div style={{ height: Math.max(0, body - 1 - last) * ROW_H }} />
            {last >= body - 1 && (
              <div className="grid-more">
                <button className="link small" onClick={() => send([{ op: "grow", sheet: sheet.id, rows: sheet.rows + 100 }])}>
                  <Icon name="plus" /> Add 100 rows
                </button>
                <button className="link small" onClick={() => send([{ op: "grow", sheet: sheet.id, cols: sheet.cols + 10 }])}>
                  <Icon name="plus" /> Add 10 columns
                </button>
              </div>
            )}
            <ChartLayer
              charts={sheet.charts ?? []}
              geo={{ left: (c) => colStarts[c] ?? HEAD_W, top: rowTop, cellAt }}
              onUpdate={updateChart}
              onDelete={(cid) => send([{ op: "delete_chart", sheet: sheet.id, id: cid }])}
            />
          </div>
        </div>
        {aiOpen && aiOn && (
          <AiPanel
            api={api}
            wbId={id}
            sheet={sheet}
            selection={sel}
            focus={focus}
            onFill={(cells) => setCells(cells)}
            onClose={() => setAiOpen(false)}
            onError={onError}
          />
        )}
        {panel && <Revisions api={api} id={id} version={wb.version} onRestored={(w) => (setWb(w), setTitle(w.title))} onClose={() => setPanel(false)} onError={onError} />}
      </div>

      {menu && <ContextMenu x={menu.x} y={menu.y} items={menu.items} onClose={() => setMenu(null)} />}
      {filterOpen && filterRect && (
        <FilterMenu
          x={filterOpen.x}
          y={filterOpen.y}
          letter={filterOpen.letter}
          rng={filterRect}
          values={values}
          current={sheet.filter?.criteria[filterOpen.letter]}
          onApply={(c) => setCriterion(filterOpen.letter, c)}
          onSort={(desc) => send([{ op: "sort", sheet: sheet.id, range: sheet.filter!.range, header: true, by: [{ col: filterOpen.letter, desc }] }])}
          onRemove={() => send([{ op: "clear_filter", sheet: sheet.id }])}
          onClose={() => setFilterOpen(null)}
        />
      )}
      {dialog === "cf" && (
        <CfDialog
          sheet={sheet}
          selection={rectName(sel)}
          onAdd={(rule) => send([{ op: "add_cf", sheet: sheet.id, rule }])}
          onDelete={(rid) => send([{ op: "delete_cf", sheet: sheet.id, id: rid }])}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog === "dv" && (
        <ValidationDialog
          sheet={sheet}
          selection={rectName(sel)}
          describe={(rule) => describeRule(rule, itemsOf(rule))}
          onAdd={(rule) => send([{ op: "add_validation", sheet: sheet.id, rule }])}
          onDelete={(rid) => send([{ op: "delete_validation", sheet: sheet.id, id: rid }])}
          onClose={() => setDialog(null)}
        />
      )}
      {colorOpen && (
        <ColorMenu
          x={colorOpen.x}
          y={colorOpen.y}
          label={colorOpen.key === "bg" ? "Fill color" : "Text color"}
          onPick={(c) => setStyles({ [colorOpen.key]: c })}
          onClose={() => setColorOpen(null)}
        />
      )}
      {pick &&
        (() => {
          const rule = ruleAt(sheet, pick.r, pick.c);
          const a = addr(pick.r, pick.c);
          return rule ? (
            <PickList
              x={pick.x}
              y={pick.y}
              items={itemsOf(rule)}
              current={display(values[a], sheet.styles[a]?.nf, sheet.styles[a]?.fmt)}
              onPick={(v) => setCells({ [a]: v })}
              onClose={() => (setPick(null), gridEl.current?.focus())}
            />
          ) : null;
        })()}
      {dialog === "chart" && (
        <ChartDialog
          range={rectName(sel.bottom > sel.top || sel.right > sel.left ? sel : (usedRect() ?? sel))}
          onCreate={(chart) => send([{ op: "add_chart", sheet: sheet.id, chart: { ...chart, id: Math.random().toString(36).slice(2, 10) } }])}
          onClose={() => setDialog(null)}
        />
      )}
      <footer className="sheet-bar">
        <div className="sheet-tabs" role="tablist">
          {wb.data.sheets.map((s) => (
            <button
              key={s.id}
              role="tab"
              aria-selected={s.id === sheet.id}
              className={`sheet-tab ${s.id === sheet.id ? "on" : ""}`}
              onClick={() => {
                if (editing) commit(null);
                setSheetId(s.id);
                setAnchor([0, 0]);
                setFocus([0, 0]);
              }}
              onDoubleClick={() => void renameSheet(s)}
              title="Double-click to rename"
            >
              {s.name}
              {s.id === sheet.id && wb.data.sheets.length > 1 && (
                <span
                  className="sheet-x"
                  role="button"
                  aria-label={`Delete sheet ${s.name}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    void deleteSheet(s);
                  }}
                >
                  <Icon name="close" size={12} />
                </span>
              )}
            </button>
          ))}
          <button className="sheet-tab add" title="Add a sheet" aria-label="Add a sheet" onClick={addSheet}>
            <Icon name="plus" size={14} />
          </button>
        </div>
        {count > 0 && (
          <span className="sel-stats muted small">
            {numbers > 0 && <>Sum {display(sum)} · Average {display(sum / numbers)} · </>}Count {count}
          </span>
        )}
      </footer>
    </div>
  );
}

function errorHelp(err: string): string {
  return (
    {
      "#DIV/0!": "Divided by zero (or by an empty cell)",
      "#REF!": "Refers to a sheet or cell that doesn't exist",
      "#NAME?": "Unknown function name, or the formula couldn't be read",
      "#VALUE!": "Text where a number was needed",
      "#N/A": "The lookup didn't find a match",
      "#NUM!": "The number is out of range",
      "#CIRC!": "The formula refers to itself, directly or through other cells",
    }[err] ?? err
  );
}

function ExportMenu({ api, id, sheet, onError }: { api: Api; id: string; sheet: string; onError: (e: unknown) => void }) {
  const ref = useRef<HTMLDetailsElement>(null);
  const run = async (f: () => Promise<void>) => {
    ref.current?.removeAttribute("open");
    try {
      await f();
    } catch (e) {
      onError(e);
    }
  };
  return (
    <details className="menu" ref={ref}>
      <summary className="button secondary">
        <Icon name="download" /> Export
      </summary>
      <div className="menu-items">
        <button className="link" onClick={() => void run(() => api.download(id, "xlsx"))}>Excel (.xlsx)</button>
        <button className="link" onClick={() => void run(() => api.download(id, "csv", sheet))}>This sheet as CSV</button>
      </div>
    </details>
  );
}

function Revisions({
  api,
  id,
  version,
  onRestored,
  onClose,
  onError,
}: {
  api: Api;
  id: string;
  version: number;
  onRestored: (w: Workbook) => void;
  onClose: () => void;
  onError: (e: unknown) => void;
}) {
  const [revs, setRevs] = useState<Revision[] | null>(null);
  useEffect(() => {
    api.revisions(id).then(setRevs).catch(onError);
  }, [api, id, version, onError]);

  async function restore(r: Revision) {
    if (!(await confirmDialog({ title: `Go back to version ${r.version}?`, text: `By ${whoDid(r.author)}, ${ago(r.updated_at)}. The current version stays in History.`, ok: "Restore" }))) return;
    try {
      onRestored(await api.restoreRevision(id, r.id));
    } catch (e) {
      onError(e);
    }
  }

  return (
    <aside className="revisions" aria-label="Version history">
      <div className="section-head">
        <h2 className="label">History</h2>
        <button className="link" onClick={onClose} aria-label="Close history">
          <Icon name="close" />
        </button>
      </div>
      {revs === null ? (
        <p className="muted small">Loading…</p>
      ) : (
        <ul className="revision-list">
          {revs.map((r, i) => (
            <li key={r.id}>
              <div className={`revision ${r.author === "amy" ? "by-amy" : ""}`}>
                <strong>{whoDid(r.author)}</strong>
                <span className="muted small">
                  {ago(r.updated_at)} · version {r.version}
                </span>
                {r.note && <span className="small">{r.note}</span>}
                {i > 0 && (
                  <button className="link small" onClick={() => void restore(r)}>
                    Restore this version
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </aside>
  );
}

