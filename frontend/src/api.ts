
const PREFIX = "amy.sheets.";

function storageGet(key: string): string {
  try {
    return localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function storageSet(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {}
}

export const getApiKey = () => storageGet(`${PREFIX}apiKey`);
export const setApiKey = (key: string) => storageSet(`${PREFIX}apiKey`, key);
export const getPref = (name: string) => storageGet(PREFIX + name);
export const setPref = (name: string, value: string) => storageSet(PREFIX + name, value);

/** The hub's Open button (or Home) signs you in after "#" (the part of a URL browsers never
 * send to the server): "amy-id=" a short-lived token naming you, exchanged here for a session,
 * or "amy-key=" the app's key (older hubs). Cleaned out of the address bar either way.
 * Returns an error to show, or "". */
export async function takeKeyFromUrl(): Promise<string> {
  const hash = window.location.hash;
  const id = hash.match(/amy-id=([^&]+)/);
  const key = hash.match(/amy-key=([^&]+)/);
  if (!id && !key) return "";
  history.replaceState(null, "", window.location.pathname + window.location.search);
  if (key) {
    setApiKey(decodeURIComponent(key[1]));
    return "";
  }
  try {
    const resp = await fetch("/api/auth/hub", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: decodeURIComponent(id![1]) }),
    });
    const body = await resp.json().catch(() => ({}));
    if (!resp.ok) return `Couldn't sign you in: ${body.detail ?? resp.statusText}. Open it again from Home.`;
    setApiKey(body.session);
    return "";
  } catch {
    return "Couldn't sign you in. Open it again from Home.";
  }
}

export class AuthError extends Error {}

export class Api {
  constructor(private key: string) {}

  authHeader() {
    return { Authorization: `Bearer ${this.key}` };
  }

  async raw(path: string, init: RequestInit = {}): Promise<Response> {
    const json = typeof init.body === "string";
    const resp = await fetch(path, {
      ...init,
      headers: { ...this.authHeader(), ...(json ? { "Content-Type": "application/json" } : {}), ...init.headers },
    });
    if (resp.status === 401) throw new AuthError("Invalid API key");
    if (!resp.ok) {
      let detail: unknown = await resp.text();
      try {
        detail = JSON.parse(detail as string).detail ?? detail;
      } catch {}
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return resp;
  }

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const resp = await this.raw(path, init);
    return (resp.status === 204 ? undefined : await resp.json()) as T;
  }

  system = () => this.request<SystemInfo>("/api/system");
  workbooks = (q = "", trash = false, order: Record<string, string> = {}) =>
    this.request<WorkbookSummary[]>(`/api/workbooks?${new URLSearchParams({ q, ...(trash ? { trash: "true" } : {}), ...order })}`);
  workbook = (id: string) => this.request<Workbook>(`/api/workbooks/${id}`);
  create = (title = "Untitled") => this.request<Workbook>("/api/workbooks", { method: "POST", body: JSON.stringify({ title }) });
  edit = (id: string, ops: Op[], extra: { title?: string; client?: string } = {}) =>
    this.request<Workbook>(`/api/workbooks/${id}`, { method: "PATCH", body: JSON.stringify({ ops, ...extra }) });
  /** An edit answered with only what changed (see applyDelta). */
  editDelta = (id: string, ops: Op[], extra: { title?: string; client?: string; undo?: boolean } = {}) =>
    this.request<Delta>(`/api/workbooks/${id}`, { method: "PATCH", body: JSON.stringify({ ops, ...extra, delta: true }) });
  /** Who else has the workbook open, and where their selection is. */
  presence = (id: string) => this.request<Peer[]>(`/api/workbooks/${id}/presence`);
  /** Say where this tab's selection is; ``gone`` when it closes (sent even as the page unloads). */
  sayWhere = (id: string, spot: { client: string; sheet?: string; range?: string; editing?: boolean; gone?: boolean }) =>
    this.raw(`/api/workbooks/${id}/presence`, { method: "POST", body: JSON.stringify(spot), keepalive: !!spot.gone }).then(() => undefined);
  trash = (id: string) => this.request<void>(`/api/workbooks/${id}`, { method: "DELETE" });
  untrash = (id: string) => this.request<Workbook>(`/api/workbooks/${id}/restore`, { method: "POST" });
  purge = (id: string) => this.request<void>(`/api/workbooks/${id}?forever=true`, { method: "DELETE" });
  revisions = (id: string) => this.request<Revision[]>(`/api/workbooks/${id}/revisions`);
  restoreRevision = (id: string, rev: string) =>
    this.request<Workbook>(`/api/workbooks/${id}/revisions/${rev}/restore`, { method: "POST" });
  settings = () =>
    this.request<{ ai_model: string | null; ai: boolean; suite_default?: { model: string | null; name: string | null } | null }>("/api/settings");
  saveSettings = (body: { ai_model: string | null }) =>
    this.request<{ ai_model: string | null; ai: boolean; suite_default?: { model: string | null; name: string | null } | null }>("/api/settings", { method: "PUT", body: JSON.stringify(body) });
  aiModels = () => this.request<{ id: string }[]>("/api/ai/models");
  aiAsk = (body: { workbook: string; sheet: string; range?: string; question: string }) =>
    this.request<{ answer: string }>("/api/ai/ask", { method: "POST", body: JSON.stringify(body) });
  aiExplain = (body: { workbook: string; sheet: string; cell: string }) =>
    this.request<{ answer: string }>("/api/ai/explain", { method: "POST", body: JSON.stringify(body) });
  aiFill = (body: { workbook: string; sheet: string; range: string; instruction: string }) =>
    this.request<{ cells: Record<string, string> }>("/api/ai/fill", { method: "POST", body: JSON.stringify(body) });
  importFile = (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return this.request<Workbook>("/api/import", { method: "POST", body: form });
  };

  /** Download an export through fetch (it needs the key header), then save it. */
  async download(id: string, format: "xlsx" | "csv", sheet?: string) {
    const resp = await this.raw(`/api/workbooks/${id}/export?format=${format}${sheet ? `&sheet=${encodeURIComponent(sheet)}` : ""}`);
    const name = /filename="([^"]+)"/.exec(resp.headers.get("content-disposition") ?? "")?.[1] ?? `workbook.${format}`;
    const url = URL.createObjectURL(await resp.blob());
    const a = Object.assign(document.createElement("a"), { href: url, download: name });
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  }
}

export type SystemInfo = { version: string; ai: boolean; trash_days: number; accounts?: boolean; me?: string | null };

export type WorkbookSummary = {
  id: string;
  title: string;
  preview: string;
  version: number;
  created_at: number;
  updated_at: number;
  updated_by: string;
  deleted_at: number | null;
  role?: "owner" | "editor" | "viewer";
};

export type BorderLine = "thin" | "medium" | "thick" | "dashed" | "dotted" | "double";
export type Borders = Partial<Record<"t" | "r" | "b" | "l", BorderLine | null>>;
export type Style = {
  b?: boolean;
  i?: boolean;
  align?: "left" | "center" | "right";
  nf?: NumberFormat;
  fmt?: string;
  bg?: string | null;
  color?: string | null;
  bd?: Borders | null;
  bdc?: string | null;
};
export type NumberFormat = "general" | "number" | "integer" | "percent" | "currency" | "date" | "text" | "custom";

export type Sheet = {
  id: string;
  name: string;
  rows: number;
  cols: number;
  cells: Record<string, string>;
  styles: Record<string, Style>;
  widths: Record<string, number>;
  merges: string[];
  freeze: { rows: number; cols: number };
  filter: Filter | null;
  cf: CfRule[];
  charts: Chart[];
  validation?: ValidationRule[];
};

export type Compare = "greater" | "less" | "greater_equal" | "less_equal" | "equal" | "not_equal" | "between" | "not_between";
export type ValidationType = "list" | "number" | "whole" | "date" | "text_length";
export type ValidationRule = {
  id: string;
  range: string;
  type: ValidationType;
  items?: string[];
  source?: string;
  op?: Compare;
  value?: string | number;
  value2?: string | number;
  reject: boolean;
  message?: string;
};

export type Criterion = { values?: string[]; contains?: string; op?: ">" | "<" | ">=" | "<=" | "=" | "<>"; value?: string | number };
export type Filter = { range: string; criteria: Record<string, Criterion> };

export type CfType = Compare | "text_contains" | "blank" | "not_blank" | "color_scale";
export type CfRule = {
  id: string;
  range: string;
  type: CfType;
  value?: string | number;
  value2?: string | number;
  style?: { bg?: string; color?: string; b?: boolean };
  low?: string;
  high?: string;
};

export type ChartType = "bar" | "horizontal_bar" | "stacked_bar" | "line" | "area" | "pie" | "scatter";
export type Chart = {
  id: string;
  type: ChartType;
  range: string;
  title: string;
  anchor: string;
  width: number;
  height: number;
  series_in: "columns" | "rows";
  header: boolean;
  src?: string;
};

export type Value = string | number | boolean | null;

export type Workbook = Omit<WorkbookSummary, "preview"> & {
  data: { sheets: Sheet[] };
  values: Record<string, Record<string, Value>>;
  left_out?: string[];
};

/** An edit's answer when only what changed is asked for: sheets send their changed cells and
 * styles (or the whole sheet), values only those that changed (or all of them). */
export type SheetPatch = { id: string; whole?: Sheet; cells?: Record<string, string | null>; styles?: Record<string, Style | null> };
export type Delta = Omit<Workbook, "data" | "values"> & {
  values?: Workbook["values"];
  delta: { base: number; order: string[]; sheets: SheetPatch[]; values?: Record<string, Record<string, Value>> };
  /** With ``undo: true``: the operations that take the workbook back to before this edit. */
  undo?: Op[];
};

/** ``current`` moved forward by a delta, or null when it doesn't start from ``current``. */
export function applyDelta(current: Workbook, d: Delta): Workbook | null {
  if (current.version !== d.delta.base) return null;
  const byId = new Map(current.data.sheets.map((s) => [s.id, s]));
  const sheets: Sheet[] = [];
  for (const p of d.delta.sheets) {
    if (p.whole) {
      sheets.push(p.whole);
      continue;
    }
    const old = byId.get(p.id);
    if (!old) return null;
    const next = { ...old, cells: { ...old.cells }, styles: { ...old.styles } };
    for (const [a, v] of Object.entries(p.cells ?? {})) {
      if (v === null) delete next.cells[a];
      else next.cells[a] = v;
    }
    for (const [a, st] of Object.entries(p.styles ?? {})) {
      if (st === null) delete next.styles[a];
      else next.styles[a] = st;
    }
    sheets.push(next);
  }
  let values = d.values;
  if (!values) {
    values = {};
    for (const id of d.delta.order) {
      const v = { ...(current.values[id] ?? {}) };
      for (const [a, x] of Object.entries(d.delta.values?.[id] ?? {})) {
        if (x === null) delete v[a];
        else v[a] = x;
      }
      values[id] = v;
    }
  }
  const { delta: _delta, values: _values, undo: _undo, ...meta } = d;
  return { ...current, ...meta, data: { sheets }, values };
}

export type Op =
  | { op: "set"; sheet: string; cells: Record<string, string | null>; check?: boolean }
  | { op: "style"; sheet: string; cells: Record<string, Style | null>; merge?: boolean }
  | { op: "width"; sheet: string; col: string; px: number }
  | { op: "grow"; sheet: string; rows?: number; cols?: number }
  | { op: "add_sheet"; name: string; id?: string }
  | { op: "rename_sheet"; sheet: string; name: string }
  | { op: "delete_sheet"; sheet: string }
  | { op: "move_sheet"; sheet: string; to: number }
  | { op: "insert_rows" | "delete_rows" | "insert_cols" | "delete_cols"; sheet: string; at: number; count: number }
  | { op: "sort"; sheet: string; range: string; by: { col: string; desc?: boolean }[]; header?: boolean }
  | { op: "set_filter"; sheet: string; range: string; criteria: Record<string, Criterion> }
  | { op: "clear_filter"; sheet: string }
  | { op: "freeze"; sheet: string; rows: number; cols: number }
  | { op: "merge" | "unmerge"; sheet: string; range: string }
  | { op: "add_cf"; sheet: string; rule: Partial<CfRule> }
  | { op: "delete_cf"; sheet: string; id: string }
  | { op: "clear_cf"; sheet: string; range?: string }
  | { op: "add_chart"; sheet: string; chart: Partial<Chart> }
  | { op: "update_chart"; sheet: string; id: string; chart: Partial<Chart> }
  | { op: "delete_chart"; sheet: string; id: string }
  | { op: "add_validation"; sheet: string; rule: Partial<ValidationRule> }
  | { op: "delete_validation"; sheet: string; id: string }
  | { op: "clear_validation"; sheet: string; range?: string }
  | { op: "set_sheet"; sheet: string; props: Partial<Pick<Sheet, "rows" | "cols" | "widths" | "merges" | "freeze" | "filter" | "cf" | "validation" | "charts">> }
  | { op: "restore_sheet"; sheet: Sheet; at: number };

export type Revision = {
  id: string;
  version: number;
  title: string;
  author: "you" | "amy" | "import" | string;
  note: string;
  created_at: number;
  updated_at: number;
};

export type ChangeEvent = {
  type: "created" | "changed" | "deleted" | "presence";
  workbook: string;
  version?: number;
  by?: string;
  client?: string | null;
  reshaped?: boolean;
  name?: string;
  sheet?: string | null;
  range?: string | null;
  editing?: boolean;
  gone?: boolean;
};

/** Someone else's open grid: who, and the cells they have selected. */
export type Peer = { client: string; name: string; sheet: string | null; range: string | null; editing: boolean };

export function whoDid(by: string): string {
  return by === "amy" ? "Amy" : by === "you" ? "You" : by === "import" ? "Imported" : by;
}

export function ago(ts: number): string {
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 7 * 86400) return `${Math.floor(s / 86400)} days ago`;
  return new Date(ts * 1000).toLocaleDateString();
}
