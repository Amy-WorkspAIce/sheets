import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Route } from "../App";
import { ago, whoDid, type Api, type NumberFormat, type Op, type Revision, type Sheet, type Style, type Workbook } from "../api";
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
import { Icon, type IconName } from "../icons";

type Props = { api: Api; id: string; onError: (e: unknown) => void; go: (r: Route) => void };

const ROW_H = 26;
const HEAD_W = 52;
const DEFAULT_W = 100;
const OVERSCAN = 8;
// This tab's id, so it can tell its own change events from Amy's or another tab's.
const CLIENT = Math.random().toString(36).slice(2, 10);

type Pos = [number, number];
type Editing = { r: number; c: number; text: string; from: "cell" | "bar" };
type Change = { forward: Op[]; backward: Op[] };
type Clip = { text: string; rows: string[][]; origin: Pos };

const FORMATS: [NumberFormat, string][] = [
  ["general", "Automatic"],
  ["number", "Number 1,000.00"],
  ["integer", "Whole 1,000"],
  ["percent", "Percent 10%"],
  ["currency", "Currency $1.00"],
  ["date", "Date 2026-01-31"],
  ["text", "Plain text"],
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
        const merged: Style = { ...s.styles[a], ...st };
        for (const k of Object.keys(st) as (keyof Style)[]) {
          if (st[k] === undefined || st[k] === false || st[k] === "general") delete merged[k];
        }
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

  // Changes from Amy or another tab: reload (once nothing of ours is in flight).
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
          const res = await api.edit(id, ops, { ...extra, client: CLIENT });
          pending.current--;
          // While more edits are in flight keep the local cells (they're newer); take values.
          setWb((w) => (pending.current && w ? { ...res, data: w.data } : res));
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

  // ---- editing cells ----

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
    if (move) moveTo([e.r + move[0], e.c + move[1]]);
    gridEl.current?.focus();
  }

  function cancel() {
    setEditing(null);
    gridEl.current?.focus();
  }

  function moveTo(p: Pos, extend = false) {
    if (!sheet) return;
    const r = Math.max(0, Math.min(sheet.rows - 1, p[0]));
    const c = Math.max(0, Math.min(sheet.cols - 1, p[1]));
    setFocus([r, c]);
    if (!extend) setAnchor([r, c]);
    reveal(r, c);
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
    const top = r * ROW_H;
    const head = ROW_H;
    if (top < el.scrollTop) el.scrollTop = top;
    else if (top + ROW_H > el.scrollTop + el.clientHeight - head) el.scrollTop = top + ROW_H - el.clientHeight + head + 2;
    let left = 0;
    for (let i = 0; i < c; i++) left += widthOf(i);
    const w = widthOf(c);
    if (left < el.scrollLeft) el.scrollLeft = left;
    else if (left + w > el.scrollLeft + el.clientWidth - HEAD_W) el.scrollLeft = left + w - el.clientWidth + HEAD_W + 2;
  }

  // ---- keyboard ----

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
    } else if (k.startsWith("Arrow")) {
      e.preventDefault();
      const d: Record<string, Pos> = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
      const step = mod ? 1000000 : 1;
      moveTo([focus[0] + d[k][0] * step, focus[1] + d[k][1] * step], e.shiftKey);
    } else if (k === "Enter") {
      e.preventDefault();
      if (e.shiftKey) moveTo([r - 1, c]);
      else startEdit();
    } else if (k === "Tab") {
      e.preventDefault();
      moveTo([r, c + (e.shiftKey ? -1 : 1)]);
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
      moveTo([r + (k === "PageDown" ? page : -page), c], e.shiftKey);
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
      // Typing a value: arrows move on, like in other spreadsheets.
      e.preventDefault();
      commit(e.key === "ArrowUp" ? [-1, 0] : [1, 0]);
    }
  }

  // ---- clipboard ----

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
        ss.push(display(values[a], sheet.styles[a]?.nf));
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
    // One value pasted over a selection fills it.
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

  // ---- mouse ----

  function onCellDown(e: React.MouseEvent, r: number, c: number) {
    if (e.button !== 0) return;
    const ed = editingRef.current;
    if (ed && ed.text.startsWith("=") && (ed.r !== r || ed.c !== c)) {
      // Building a formula: clicking a cell adds its address.
      e.preventDefault();
      setEditing({ ...ed, text: ed.text + addr(r, c) });
      return;
    }
    if (ed) commit(null);
    if (e.shiftKey) setFocus([r, c]);
    else {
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

  // ---- sheets ----

  function addSheet() {
    if (!wb) return;
    let n = wb.data.sheets.length + 1;
    while (wb.data.sheets.some((s) => s.name.toLowerCase() === `sheet${n}`)) n++;
    const newId = Math.random().toString(36).slice(2, 10);
    send([{ op: "add_sheet", name: `Sheet${n}`, id: newId }]);
    queue.current = queue.current.then(() => setSheetId(newId));
  }

  function renameSheet(s: Sheet) {
    const name = prompt("Sheet name:", s.name);
    if (name && name.trim() && name.trim() !== s.name) send([{ op: "rename_sheet", sheet: s.id, name: name.trim() }]);
  }

  function deleteSheet(s: Sheet) {
    if (!wb || wb.data.sheets.length < 2) return;
    if (!confirm(`Delete the sheet "${s.name}"? It stays in the workbook's History.`)) return;
    const other = wb.data.sheets.find((x) => x.id !== s.id)!;
    setSheetId(other.id);
    send([{ op: "delete_sheet", sheet: s.id }]);
  }

  // ---- scrolling (only the rows in view are drawn) ----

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

  if (!wb || !sheet) return <div className="page muted">Loading…</div>;

  const first = Math.max(0, Math.floor(view.top / ROW_H) - OVERSCAN);
  const last = Math.min(sheet.rows - 1, Math.ceil((view.top + view.height) / ROW_H) + OVERSCAN);
  const focusAddr = addr(focus[0], focus[1]);
  const focusStyle = sheet.styles[focusAddr] ?? {};
  const barText = editing ? editing.text : rawAt(focus[0], focus[1]);
  const totalW = HEAD_W + cols.reduce((sum, c) => sum + widthOf(c), 0);

  // Sum / average / count of the selection, like the status bar in other spreadsheets.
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
          {tool("alignLeft", "Align left", () => setStyles({ align: "left" }), focusStyle.align === "left")}
          {tool("alignCenter", "Center", () => setStyles({ align: "center" }), focusStyle.align === "center")}
          {tool("alignRight", "Align right", () => setStyles({ align: "right" }), focusStyle.align === "right")}
        </span>
        <select
          aria-label="Number format"
          value={focusStyle.nf ?? "general"}
          onChange={(e) => {
            setStyles({ nf: e.target.value as NumberFormat });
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
                  style={{ width: widthOf(c) }}
                  onMouseDown={(e) => {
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
            <div style={{ height: first * ROW_H }} />
            {Array.from({ length: last - first + 1 }, (_, i) => first + i).map((r) => (
              <div key={r} className="grid-row" style={{ height: ROW_H }}>
                <div
                  className={`grid-rowhead ${r >= sel.top && r <= sel.bottom ? "on" : ""}`}
                  style={{ width: HEAD_W }}
                  onMouseDown={(e) => {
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
                  const inSel = r >= sel.top && r <= sel.bottom && c >= sel.left && c <= sel.right;
                  const isFocus = r === focus[0] && c === focus[1];
                  const isEditing = editing?.from === "cell" && editing.r === r && editing.c === c;
                  return (
                    <div
                      key={c}
                      className={`grid-cell ${inSel ? "sel" : ""} ${isFocus ? "focus" : ""} ${isError(v) ? "err" : ""}`}
                      style={{
                        width: widthOf(c),
                        textAlign: alignOf(v, st),
                        fontWeight: st?.b ? 700 : undefined,
                        fontStyle: st?.i ? "italic" : undefined,
                      }}
                      onMouseDown={(e) => onCellDown(e, r, c)}
                      onMouseEnter={() => selecting.current && setFocus([r, c])}
                      onDoubleClick={() => startEdit()}
                      title={isError(v) ? errorHelp(String(v)) : undefined}
                    >
                      {isEditing ? (
                        <input
                          ref={cellInput}
                          className="cell-input"
                          value={editing.text}
                          onChange={(e) => setEditing({ ...editing, text: e.target.value })}
                          onKeyDown={onEditKey}
                          onBlur={() => editingRef.current?.from === "cell" && commit(null)}
                        />
                      ) : (
                        display(v, st?.nf)
                      )}
                    </div>
                  );
                })}
              </div>
            ))}
            <div style={{ height: (sheet.rows - 1 - last) * ROW_H }} />
            {last >= sheet.rows - 1 && (
              <div className="grid-more">
                <button className="link small" onClick={() => send([{ op: "grow", sheet: sheet.id, rows: sheet.rows + 100 }])}>
                  <Icon name="plus" /> Add 100 rows
                </button>
                <button className="link small" onClick={() => send([{ op: "grow", sheet: sheet.id, cols: sheet.cols + 10 }])}>
                  <Icon name="plus" /> Add 10 columns
                </button>
              </div>
            )}
          </div>
        </div>
        {panel && <Revisions api={api} id={id} version={wb.version} onRestored={(w) => (setWb(w), setTitle(w.title))} onClose={() => setPanel(false)} onError={onError} />}
      </div>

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
              onDoubleClick={() => renameSheet(s)}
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
                    deleteSheet(s);
                  }}
                >
                  ×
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
    if (!confirm(`Go back to version ${r.version} (${whoDid(r.author)}, ${ago(r.updated_at)})? The current version stays in History.`)) return;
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

