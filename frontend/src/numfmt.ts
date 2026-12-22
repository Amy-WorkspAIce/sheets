/**
 * Custom number formats in Excel's pattern language, the same code as the server's
 * backend/app/numfmt.py (both are checked against numfmt-cases.json).
 */

type Tok = [string, string];

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const DATE_CODES = "ymdhs";

export function sections(pattern: string): string[] {
  const out: string[] = [];
  let cur = "";
  let i = 0;
  while (i < pattern.length) {
    const ch = pattern[i];
    if (ch === '"') {
      let j = pattern.indexOf('"', i + 1);
      j = j < 0 ? pattern.length - 1 : j;
      cur += pattern.slice(i, j + 1);
      i = j + 1;
      continue;
    }
    if ("\\_*".includes(ch) && i + 1 < pattern.length) {
      cur += pattern.slice(i, i + 2);
      i += 2;
      continue;
    }
    if (ch === "[") {
      let j = pattern.indexOf("]", i);
      j = j < 0 ? pattern.length - 1 : j;
      cur += pattern.slice(i, j + 1);
      i = j + 1;
      continue;
    }
    if (ch === ";") {
      out.push(cur);
      cur = "";
    } else cur += ch;
    i++;
  }
  out.push(cur);
  return out;
}

export function tokens(s: string): Tok[] {
  const out: Tok[] = [];
  let i = 0;
  while (i < s.length) {
    const ch = s[i];
    const low = ch.toLowerCase();
    if (ch === '"') {
      let j = s.indexOf('"', i + 1);
      j = j < 0 ? s.length : j;
      out.push(["lit", s.slice(i + 1, j)]);
      i = j + 1;
    } else if (ch === "\\" && i + 1 < s.length) {
      out.push(["lit", s[i + 1]]);
      i += 2;
    } else if (ch === "_" && i + 1 < s.length) {
      out.push(["lit", " "]);
      i += 2;
    } else if (ch === "*" && i + 1 < s.length) {
      i += 2;
    } else if (ch === "[") {
      const j = s.indexOf("]", i);
      i = j < 0 ? s.length : j + 1;
    } else if (s.slice(i, i + 7).toLowerCase() === "general") {
      out.push(["general", ""]);
      i += 7;
    } else if (s.slice(i, i + 5).toUpperCase() === "AM/PM") {
      out.push(["ampm", s.slice(i, i + 5)]);
      i += 5;
    } else if (s.slice(i, i + 3).toUpperCase() === "A/P") {
      out.push(["ap", s.slice(i, i + 3)]);
      i += 3;
    } else if ("0#?".includes(ch)) {
      out.push(["digit", ch]);
      i++;
    } else if (".,%@".includes(ch)) {
      out.push([({ ".": "dot", ",": "comma", "%": "pct", "@": "text" } as Record<string, string>)[ch], ch]);
      i++;
    } else if (low === "e" && i + 1 < s.length && "+-".includes(s[i + 1])) {
      out.push(["exp", s[i + 1]]);
      i += 2;
    } else if (DATE_CODES.includes(low)) {
      let j = i;
      while (j < s.length && s[j].toLowerCase() === low) j++;
      out.push(["date", low.repeat(j - i)]);
      i = j;
    } else {
      out.push(["lit", ch]);
      i++;
    }
  }
  return out;
}

export function isDatePattern(pattern: string): boolean {
  const toks = tokens(sections(pattern || "")[0]);
  return toks.some(([k]) => k === "date") && !toks.some(([k]) => k === "digit");
}

function general(v: number): string {
  if (Number.isInteger(v) && Math.abs(v) < 1e15) return String(v);
  return String(Number(v.toPrecision(10)));
}

function fixed(x: number, digits: number): [string, string] {
  const text = Math.abs(x).toFixed(digits + 5);
  const [whole, frac = ""] = text.split(".");
  const keep = frac.slice(0, digits);
  const rest = frac.slice(digits);
  let n = BigInt(whole + keep || "0");
  if (rest && rest[0] >= "5") n += 1n;
  const s = n.toString().padStart(digits + 1, "0");
  return [digits ? s.slice(0, -digits) : s, digits ? s.slice(-digits) : ""];
}

function group(digits: string): string {
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

function numberPart(value: number, toks: Tok[]): string {
  const kinds = toks.map(([k]) => k);
  if (!kinds.includes("digit")) {
    const out: string[] = [];
    for (const [k, t] of toks) {
      if (k === "general") out.push(general(value));
      else if (k === "pct") out.push("%");
      else if (k === "lit" || k === "dot" || k === "comma") out.push(t);
    }
    return kinds.includes("general") ? out.join("") : out.join("") || general(value);
  }
  const first = kinds.indexOf("digit");
  const last = kinds.lastIndexOf("digit");
  let dot: number | null = null;
  for (let i = first; i <= last; i++) if (kinds[i] === "dot") {
    dot = i;
    break;
  }
  const expAt = kinds.indexOf("exp");
  const exp = expAt < 0 ? null : expAt;
  const endInt = dot !== null ? dot : exp !== null ? exp : last + 1;
  const range = (a: number, b: number) => Array.from({ length: Math.max(0, b - a) }, (_, k) => a + k);
  const intPh = range(first, endInt).filter((i) => kinds[i] === "digit");
  const fracEnd = exp !== null ? exp : last + 1;
  const fracPh = dot !== null ? range(dot + 1, fracEnd).filter((i) => kinds[i] === "digit") : [];
  const expPh = exp ? range(exp + 1, kinds.length).filter((i) => kinds[i] === "digit") : [];
  const grouping = range(first, intPh.length ? intPh[intPh.length - 1] : first).some((i) => kinds[i] === "comma");
  let scale = 0;
  for (const start of new Set([intPh.length ? intPh[intPh.length - 1] + 1 : first, last + 1])) {
    let j = start;
    while (j < kinds.length && kinds[j] === "comma") {
      scale++;
      j++;
    }
  }
  let v = (Math.abs(value) * 100 ** kinds.filter((k) => k === "pct").length) / 1000 ** scale;
  let exponent = 0;
  if (exp !== null && v) {
    exponent = Math.floor(Math.log10(v)) - (Math.max(1, intPh.length) - 1);
    v = v / 10 ** exponent;
    const [w] = fixed(v, fracPh.length);
    if (w.length > Math.max(1, intPh.length)) {
      exponent += 1;
      v = v / 10;
    }
  }
  let [whole, frac] = fixed(v, fracPh.length);
  const zeros = intPh.filter((i) => toks[i][1] === "0").length;
  if (whole === "0" && zeros === 0) whole = "";
  whole = whole.padStart(zeros, "0");
  const fracChars = frac.split("");
  for (let n = fracPh.length - 1; n >= 0; n--) {
    const mark = toks[fracPh[n]][1];
    if (fracChars[n] !== "0" || mark === "0") break;
    fracChars[n] = mark === "?" ? " " : "";
  }
  const fill = new Map<number, string>();
  if (grouping) {
    for (const i of intPh) fill.set(i, "");
    if (intPh.length) fill.set(intPh[0], whole ? group(whole) : "");
  } else {
    let rest = whole;
    for (const i of [...intPh].reverse()) {
      const mark = toks[i][1];
      if (rest) {
        fill.set(i, rest[rest.length - 1]);
        rest = rest.slice(0, -1);
      } else fill.set(i, mark === "0" ? "0" : mark === "?" ? " " : "");
    }
    if (intPh.length && rest) fill.set(intPh[0], rest + fill.get(intPh[0]));
  }
  fracPh.forEach((i, n) => fill.set(i, fracChars[n]));
  if (exp !== null) {
    const digits = String(Math.abs(exponent)).padStart(expPh.filter((i) => toks[i][1] === "0").length, "0");
    for (const i of expPh) fill.set(i, "");
    if (expPh.length) fill.set(expPh[0], digits);
  }
  const out: string[] = [];
  toks.forEach(([k, t], i) => {
    if (fill.has(i)) out.push(fill.get(i)!);
    else if (k === "dot") out.push(i === dot ? "." : t);
    else if (k === "comma") return;
    else if (k === "pct") out.push("%");
    else if (k === "exp") out.push("E" + (exponent < 0 ? "-" : t === "+" ? "+" : ""));
    else if (k === "general") out.push(general(v));
    else if (k === "lit" || k === "date" || k === "ampm" || k === "ap") out.push(t);
  });
  return out.join("");
}

function datePart(v: number, toks: Tok[]): string {
  if (v < 0 || v >= 2958466) return "#NUM!";
  const ms = Date.UTC(1899, 11, 30) + Math.trunc(v) * 86400000 + Math.round((v - Math.trunc(v)) * 86400) * 1000;
  const d = new Date(ms);
  const year = d.getUTCFullYear();
  const month = d.getUTCMonth();
  const day = d.getUTCDate();
  const hour = d.getUTCHours();
  const twelve = toks.some(([k]) => k === "ampm" || k === "ap");
  const codes = toks.map(([k], i) => (k === "date" ? i : -1)).filter((i) => i >= 0);
  const out: string[] = [];
  toks.forEach(([k, t], i) => {
    if (k === "date") {
      const n = t.length;
      const pos = codes.indexOf(i);
      const prev = pos > 0 ? toks[codes[pos - 1]][1][0] : "";
      const next = pos + 1 < codes.length ? toks[codes[pos + 1]][1][0] : "";
      const pad = (x: number, w: number) => String(x).padStart(w, "0");
      if (t[0] === "y") out.push(n <= 2 ? String(year).slice(-2) : String(year));
      else if (t[0] === "m" && n <= 2 && (prev === "h" || next === "s")) out.push(pad(d.getUTCMinutes(), n));
      else if (t[0] === "m") {
        const name = MONTHS[month];
        out.push(n <= 2 ? pad(month + 1, n) : n === 3 ? name.slice(0, 3) : n === 4 ? name : name[0]);
      } else if (t[0] === "d") {
        const name = DAYS[(d.getUTCDay() + 6) % 7];
        out.push(n <= 2 ? pad(day, n) : n === 3 ? name.slice(0, 3) : name);
      } else if (t[0] === "h") out.push(pad(twelve ? hour % 12 || 12 : hour, Math.min(n, 2)));
      else out.push(pad(d.getUTCSeconds(), Math.min(n, 2)));
    } else if (k === "ampm") out.push(hour < 12 ? "AM" : "PM");
    else if (k === "ap") out.push(hour < 12 ? "A" : "P");
    else if (k === "general") out.push(general(v));
    else if (k !== "text") out.push(t);
  });
  return out.join("");
}

/** How a value shows with a custom pattern. */
export function render(value: string | number | boolean, pattern: string): string {
  const secs = sections(pattern || "General");
  if (typeof value === "boolean") return value ? "TRUE" : "FALSE";
  if (typeof value === "string") {
    let sec: string;
    if (secs.length >= 4) sec = secs[3];
    else if (secs[0].includes("@") && secs.length === 1) sec = secs[0];
    else return value;
    return tokens(sec)
      .filter(([k]) => k === "lit" || k === "text")
      .map(([k, t]) => (k === "text" ? value : t))
      .join("");
  }
  const v = value;
  let sign = "";
  let sec: string;
  if (v < 0 && secs.length >= 2 && secs[1].trim()) sec = secs[1];
  else if (v === 0 && secs.length >= 3) sec = secs[2];
  else {
    sec = secs[0];
    sign = v < 0 ? "-" : "";
  }
  const toks = tokens(sec);
  if (toks.some(([k]) => k === "date") && !toks.some(([k]) => k === "digit")) return sign ? "#NUM!" : datePart(v, toks);
  const text = numberPart(v, toks);
  if (sign && /[1-9]/.test(text)) return "-" + text;
  return text;
}
