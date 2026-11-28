"""The formula engine: parses what's typed in cells and computes every formula server-side, so
Amy (and exports) always see the same values as the grid.

Cells hold what was typed. ``parse_input`` turns plain input into a value (numbers, percents,
currency, booleans, ISO dates as date serials like Excel's); input starting with ``=`` is a
formula, parsed by a small Pratt parser into a tree and evaluated with memoization and cycle
detection. Errors are values (``#DIV/0!``, ``#REF!``...), as in every spreadsheet.
"""

import datetime as dt
import math
import re
import statistics
from collections.abc import Callable
from dataclasses import dataclass

# ---- addresses ----

MAX_COLS = 702  # A..ZZ
MAX_ROWS = 100_000
CELL = re.compile(r"^\$?([A-Za-z]{1,2})\$?(\d{1,6})$")


def col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def col_name(index: int) -> str:
    s = ""
    index += 1
    while index:
        index, r = divmod(index - 1, 26)
        s = chr(65 + r) + s
    return s


def parse_ref(ref: str) -> tuple[int, int] | None:
    """(row, col), 0-based, of "B3" / "$B$3"; None if it isn't an address."""
    m = CELL.match(ref.strip())
    if not m:
        return None
    col, row = col_index(m[1]), int(m[2]) - 1
    if not (0 <= col < MAX_COLS and 0 <= row < MAX_ROWS):
        return None
    return row, col


def addr(row: int, col: int) -> str:
    return f"{col_name(col)}{row + 1}"


def parse_range(text: str) -> tuple[int, int, int, int] | None:
    """(top, left, bottom, right) of "A1:C5" (or a single cell)."""
    parts = text.strip().split(":")
    if len(parts) == 1:
        p = parse_ref(parts[0])
        return (p[0], p[1], p[0], p[1]) if p else None
    if len(parts) != 2:
        return None
    a, b = parse_ref(parts[0]), parse_ref(parts[1])
    if not a or not b:
        return None
    return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])


# ---- values ----


class Err(str):
    """An error value (#DIV/0! ...). A str subclass so it serializes as its text."""


DIV0, REF, NAME, VALUE, NA, CIRC, NUM = (Err(e) for e in
    ("#DIV/0!", "#REF!", "#NAME?", "#VALUE!", "#N/A", "#CIRC!", "#NUM!"))  # fmt: skip
ERRORS = {str(e): e for e in (DIV0, REF, NAME, VALUE, NA, CIRC, NUM)}

EPOCH = dt.date(1899, 12, 30)


def date_serial(d: dt.date) -> int:
    return (d - EPOCH).days


def serial_date(n: float) -> dt.date:
    return EPOCH + dt.timedelta(days=int(n))


NUMBER = re.compile(r"^[-+]?(\d{1,3}(,\d{3})+|\d+)?(\.\d+)?([eE][-+]?\d+)?$")
DATE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")


def parse_input(raw: str):
    """(value, suggested number format or None) for something typed into a cell."""
    s = raw.strip()
    if s == "":
        return None, None
    up = s.upper()
    if up in ("TRUE", "FALSE"):
        return up == "TRUE", None
    if up in ERRORS:
        return ERRORS[up], None
    fmt = None
    t = s
    if t.startswith(("$", "-$")):
        t, fmt = t.replace("$", "", 1), "currency"
    if t.endswith("%"):
        t, fmt = t[:-1], "percent"
    if t and NUMBER.match(t) and any(c.isdigit() for c in t):
        n = float(t.replace(",", ""))
        if fmt == "percent":
            n /= 100
        return (int(n) if n.is_integer() and abs(n) < 1e15 else n), fmt
    if m := DATE.match(s):
        try:
            return date_serial(dt.date(int(m[1]), int(m[2]), int(m[3]))), "date"
        except ValueError:
            pass
    return s, None


# ---- parsing ----


@dataclass
class Tok:
    kind: str  # num str ref name op ( ) , : err bool
    text: str


TOKEN = re.compile(
    r"""\s*(?:
      (?P<num>\d+(?:\.\d*)?(?:[eE][-+]?\d+)?|\.\d+(?:[eE][-+]?\d+)?)
    | (?P<str>"(?:[^"]|"")*")
    | (?P<sheet>'(?:[^']|'')+'!|[A-Za-z_][\w.]*!)
    | (?P<err>\#(?:DIV/0!|REF!|NAME\?|VALUE!|N/A|NUM!|CIRC!))
    | (?P<name>\$?[A-Za-z_][\w.]*\$?\d*)
    | (?P<op><>|<=|>=|[-+*/^&=<>%])
    | (?P<punct>[(),:;])
    )""",
    re.X,
)


class FormulaError(Exception):
    pass


def tokenize(src: str) -> list[Tok]:
    out, pos = [], 0
    while pos < len(src):
        if src[pos:].strip() == "":
            break
        m = TOKEN.match(src, pos)
        if not m or m.end() == pos:
            raise FormulaError(f"Unexpected {src[pos : pos + 10]!r}")
        pos = m.end()
        kind = m.lastgroup or ""
        text = m[kind].strip() if kind else ""
        if kind == "punct":
            kind = "," if text == ";" else text
        out.append(Tok(kind, text))
    return out


# Tree nodes are tuples: ("num", v) ("str", v) ("bool", v) ("err", v) ("ref", sheet, r, c)
# ("range", sheet, t, l, b, r) ("call", NAME, [args]) ("bin", op, a, b) ("neg", a) ("pct", a)


class Parser:
    PREC = {"=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1, ">=": 1, "&": 2, "+": 3, "-": 3,
            "*": 4, "/": 4, "^": 5}  # fmt: skip

    def __init__(self, src: str):
        self.toks = tokenize(src)
        self.i = 0

    def peek(self) -> Tok | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self) -> Tok:
        t = self.peek()
        if t is None:
            raise FormulaError("The formula ends too soon")
        self.i += 1
        return t

    def parse(self):
        node = self.expr(0)
        if self.peek() is not None:
            raise FormulaError(f"Unexpected {self.peek().text!r}")
        return node

    def expr(self, min_prec: int):
        left = self.unary()
        while (t := self.peek()) and t.kind == "op" and t.text in self.PREC:
            prec = self.PREC[t.text]
            if prec < min_prec:
                break
            self.take()
            # ^ groups to the right; everything else to the left.
            right = self.expr(prec if t.text == "^" else prec + 1)
            left = ("bin", t.text, left, right)
        return left

    def unary(self):
        t = self.peek()
        if t and t.kind == "op" and t.text in "+-":
            self.take()
            inner = self.unary()
            return ("neg", inner) if t.text == "-" else inner
        node = self.postfix(self.atom())
        return node

    def postfix(self, node):
        while (t := self.peek()) and t.kind == "op" and t.text == "%":
            self.take()
            node = ("pct", node)
        return node

    def atom(self):
        t = self.take()
        if t.kind == "num":
            return ("num", float(t.text))
        if t.kind == "str":
            return ("str", t.text[1:-1].replace('""', '"'))
        if t.kind == "err":
            return ("err", ERRORS.get(t.text.upper(), VALUE))
        if t.kind == "(":
            node = self.expr(0)
            if self.take().kind != ")":
                raise FormulaError("Missing )")
            return node
        sheet = None
        if t.kind == "sheet":
            sheet = t.text[:-1]
            if sheet.startswith("'"):
                sheet = sheet[1:-1].replace("''", "'")
            t = self.take()
            if t.kind != "name":
                raise FormulaError("Expected a cell after the sheet name")
        if t.kind == "name":
            nxt = self.peek()
            if sheet is None and nxt and nxt.kind == "(":
                self.take()
                args = []
                if self.peek() and self.peek().kind == ")":
                    self.take()
                else:
                    while True:
                        args.append(self.expr(0))
                        sep = self.take()
                        if sep.kind == ")":
                            break
                        if sep.kind != ",":
                            raise FormulaError("Expected , or )")
                return ("call", t.text.upper(), args)
            if sheet is None and t.text.upper() in ("TRUE", "FALSE"):
                return ("bool", t.text.upper() == "TRUE")
            start = parse_ref(t.text)
            if start is None:
                raise FormulaError(f"Unknown name {t.text}")
            if self.peek() and self.peek().kind == ":":
                self.take()
                end_tok = self.take()
                end = parse_ref(end_tok.text) if end_tok.kind == "name" else None
                if end is None:
                    raise FormulaError("Expected a cell after :")
                return ("range", sheet, min(start[0], end[0]), min(start[1], end[1]),
                        max(start[0], end[0]), max(start[1], end[1]))  # fmt: skip
            return ("ref", sheet, start[0], start[1])
        raise FormulaError(f"Unexpected {t.text!r}")


def parse(formula: str):
    """The tree for a formula (without its leading =). Raises FormulaError."""
    return Parser(formula).parse()


# ---- evaluation ----


class Range:
    """A rectangular block of values (rows of columns)."""

    def __init__(self, rows: list[list]):
        self.rows = rows

    def flat(self) -> list:
        return [v for row in self.rows for v in row]


class _Raise(Exception):
    def __init__(self, err: Err):
        self.err = err


def _num(v) -> float:
    if isinstance(v, Err):
        raise _Raise(v)
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, int | float):
        return float(v)
    if v is None or v == "":
        return 0.0
    val, _ = parse_input(str(v))
    if isinstance(val, int | float) and not isinstance(val, bool):
        return float(val)
    raise _Raise(VALUE)


def _text(v) -> str:
    if isinstance(v, Err):
        raise _Raise(v)
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return f"{v:.15g}"
    return str(v)


def _bool(v) -> bool:
    if isinstance(v, Err):
        raise _Raise(v)
    if isinstance(v, str):
        if v.upper() in ("TRUE", "FALSE"):
            return v.upper() == "TRUE"
        raise _Raise(VALUE)
    return bool(v)


def _numbers(args) -> list[float]:
    """Numbers in the arguments: ranges skip text and blanks (like spreadsheets do)."""
    out = []
    for a in args:
        if isinstance(a, Range):
            for v in a.flat():
                if isinstance(v, Err):
                    raise _Raise(v)
                if isinstance(v, int | float) and not isinstance(v, bool):
                    out.append(float(v))
        else:
            out.append(_num(a))
    return out


def _criteria(crit) -> Callable[[object], bool]:
    """SUMIF/COUNTIF criteria: 5, ">5", "<>x", "app*"."""
    if isinstance(crit, int | float) and not isinstance(crit, bool):
        return lambda v: isinstance(v, int | float) and not isinstance(v, bool) and v == crit
    s = _text(crit)
    m = re.match(r"^(<=|>=|<>|<|>|=)?(.*)$", s, re.S)
    op, rest = (m[1] or "="), m[2]
    target, _ = parse_input(rest)
    if isinstance(target, int | float) and not isinstance(target, bool):
        t = float(target)

        def test_num(v):
            if not isinstance(v, int | float) or isinstance(v, bool):
                return op == "<>"
            return {"=": v == t, "<>": v != t, "<": v < t, ">": v > t, "<=": v <= t,
                    ">=": v >= t}[op]  # fmt: skip

        return test_num
    pattern = re.compile(
        "^" + re.escape(rest.lower()).replace(r"\*", ".*").replace(r"\?", ".") + "$", re.S
    )

    def test_text(v):
        hit = bool(pattern.match(_text(v).lower())) if v is not None else rest == ""
        return hit if op == "=" else not hit if op == "<>" else False

    return test_text


def _round(x: float, digits: int, mode: str) -> float:
    f = 10.0**digits
    if mode == "up":
        return math.copysign(math.ceil(abs(x) * f - 1e-9) / f, x)
    if mode == "down":
        return math.copysign(math.floor(abs(x) * f + 1e-9) / f, x)
    return math.copysign(math.floor(abs(x) * f + 0.5) / f, x)


def _lookup_eq(a, b) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return a.lower() == b.lower()
    if isinstance(a, int | float) and isinstance(b, int | float):
        return float(a) == float(b)
    return a == b


def _match(value, values: list, mode: int) -> int | None:
    if mode == 0:
        return next((i for i, v in enumerate(values) if _lookup_eq(v, value)), None)
    best = None
    for i, v in enumerate(values):  # sorted ascending: last value <= the target
        if v is None:
            continue
        try:
            if (mode == 1 and _cmp(v, value) <= 0) or (mode == -1 and _cmp(v, value) >= 0):
                best = i
        except _Raise:
            continue
    return best


def _cmp(a, b) -> int:
    if isinstance(a, int | float) and isinstance(b, int | float):
        return (a > b) - (a < b)
    if isinstance(a, str) and isinstance(b, str):
        a, b = a.lower(), b.lower()
        return (a > b) - (a < b)
    raise _Raise(VALUE)


def _arg_range(a) -> Range:
    return a if isinstance(a, Range) else Range([[a]])


FUNCTIONS: dict[str, Callable] = {}


def fn(*names: str):
    def wrap(f):
        for n in names:
            FUNCTIONS[n] = f
        return f

    return wrap


@fn("SUM")
def _sum(*a):
    return sum(_numbers(a))


@fn("PRODUCT")
def _product(*a):
    return math.prod(_numbers(a))


@fn("AVERAGE")
def _average(*a):
    ns = _numbers(a)
    if not ns:
        raise _Raise(DIV0)
    return sum(ns) / len(ns)


@fn("MEDIAN")
def _median(*a):
    ns = _numbers(a)
    if not ns:
        raise _Raise(NUM)
    return statistics.median(ns)


@fn("MIN")
def _min(*a):
    return min(_numbers(a), default=0)


@fn("MAX")
def _max(*a):
    return max(_numbers(a), default=0)


@fn("COUNT")
def _count(*a):
    n = 0
    for x in a:
        vals = x.flat() if isinstance(x, Range) else [x]
        n += sum(1 for v in vals if isinstance(v, int | float) and not isinstance(v, bool))
    return n


@fn("COUNTA")
def _counta(*a):
    return sum(1 for x in a for v in _arg_range(x).flat() if v is not None and v != "")


@fn("COUNTBLANK")
def _countblank(*a):
    return sum(1 for x in a for v in _arg_range(x).flat() if v is None or v == "")


@fn("ABS")
def _abs(x):
    return abs(_num(x))


@fn("SQRT")
def _sqrt(x):
    n = _num(x)
    if n < 0:
        raise _Raise(NUM)
    return math.sqrt(n)


@fn("POWER")
def _power(a, b):
    try:
        return _num(a) ** _num(b)
    except (OverflowError, ZeroDivisionError):
        raise _Raise(NUM) from None


@fn("MOD")
def _mod(a, b):
    d = _num(b)
    if d == 0:
        raise _Raise(DIV0)
    return _num(a) % d


@fn("INT")
def _int(x):
    return math.floor(_num(x))


@fn("ROUND")
def _round_f(x, d=0):
    return _round(_num(x), int(_num(d)), "half")


@fn("ROUNDUP")
def _roundup(x, d=0):
    return _round(_num(x), int(_num(d)), "up")


@fn("ROUNDDOWN")
def _rounddown(x, d=0):
    return _round(_num(x), int(_num(d)), "down")


@fn("IF")
def _if(cond, yes=True, no=False):
    return yes if _bool(cond) else no


@fn("AND")
def _and(*a):
    return all(_bool(v) for x in a for v in _arg_range(x).flat() if v is not None)


@fn("OR")
def _or(*a):
    return any(_bool(v) for x in a for v in _arg_range(x).flat() if v is not None)


@fn("NOT")
def _not(x):
    return not _bool(x)


@fn("CONCAT", "CONCATENATE")
def _concat(*a):
    return "".join(_text(v) for x in a for v in _arg_range(x).flat())


@fn("TEXTJOIN")
def _textjoin(sep, skip_empty, *a):
    vals = [_text(v) for x in a for v in _arg_range(x).flat()]
    return _text(sep).join(v for v in vals if v or not _bool(skip_empty))


@fn("LEN")
def _len(x):
    return len(_text(x))


@fn("UPPER")
def _upper(x):
    return _text(x).upper()


@fn("LOWER")
def _lower(x):
    return _text(x).lower()


@fn("PROPER")
def _proper(x):
    return _text(x).title()


@fn("TRIM")
def _trim(x):
    return " ".join(_text(x).split())


@fn("LEFT")
def _left(x, n=1):
    return _text(x)[: int(_num(n))]


@fn("RIGHT")
def _right(x, n=1):
    k = int(_num(n))
    return _text(x)[-k:] if k else ""


@fn("MID")
def _mid(x, start, n):
    s = int(_num(start)) - 1
    if s < 0:
        raise _Raise(VALUE)
    return _text(x)[s : s + int(_num(n))]


@fn("TODAY")
def _today():
    return date_serial(dt.date.today())


@fn("NOW")
def _now():
    now = dt.datetime.now()
    return date_serial(now.date()) + (now.hour * 3600 + now.minute * 60 + now.second) / 86400


@fn("DATE")
def _date(y, m, d):
    try:
        base = dt.date(int(_num(y)), 1, 1)
        months = int(_num(m)) - 1
        year, month = base.year + months // 12, months % 12 + 1
        return date_serial(dt.date(year, month, 1)) + int(_num(d)) - 1
    except (ValueError, OverflowError):
        raise _Raise(NUM) from None


@fn("YEAR")
def _year(x):
    return serial_date(_num(x)).year


@fn("MONTH")
def _month(x):
    return serial_date(_num(x)).month


@fn("DAY")
def _day(x):
    return serial_date(_num(x)).day


@fn("IFERROR")
def _iferror(x, fallback):
    return fallback if isinstance(x, Err) else x


@fn("ISBLANK")
def _isblank(x):
    return x is None or x == ""


@fn("ISNUMBER")
def _isnumber(x):
    return isinstance(x, int | float) and not isinstance(x, bool)


@fn("ISTEXT")
def _istext(x):
    return isinstance(x, str) and not isinstance(x, Err)


@fn("ISERROR")
def _iserror(x):
    return isinstance(x, Err)


@fn("SUMIF")
def _sumif(rng, crit, sum_rng=None):
    test = _criteria(crit)
    keys = _arg_range(rng).flat()
    vals = _arg_range(sum_rng).flat() if sum_rng is not None else keys
    return sum(_num(v) for k, v in zip(keys, vals, strict=False) if test(k) and v is not None)


@fn("COUNTIF")
def _countif(rng, crit):
    test = _criteria(crit)
    return sum(1 for v in _arg_range(rng).flat() if test(v))


@fn("AVERAGEIF")
def _averageif(rng, crit, avg_rng=None):
    test = _criteria(crit)
    keys = _arg_range(rng).flat()
    vals = _arg_range(avg_rng).flat() if avg_rng is not None else keys
    picked = [_num(v) for k, v in zip(keys, vals, strict=False) if test(k) and v is not None]
    if not picked:
        raise _Raise(DIV0)
    return sum(picked) / len(picked)


@fn("VLOOKUP")
def _vlookup(value, table, col, approx=True):
    rows = _arg_range(table).rows
    c = int(_num(col)) - 1
    if not rows or c < 0 or c >= len(rows[0]):
        raise _Raise(REF)
    i = _match(value, [r[0] for r in rows], 1 if _bool(approx) else 0)
    if i is None:
        raise _Raise(NA)
    return rows[i][c]


@fn("HLOOKUP")
def _hlookup(value, table, row, approx=True):
    rows = _arg_range(table).rows
    r = int(_num(row)) - 1
    if not rows or r < 0 or r >= len(rows):
        raise _Raise(REF)
    i = _match(value, rows[0], 1 if _bool(approx) else 0)
    if i is None:
        raise _Raise(NA)
    return rows[r][i]


@fn("MATCH")
def _match_f(value, rng, mode=1):
    i = _match(value, _arg_range(rng).flat(), int(_num(mode)))
    if i is None:
        raise _Raise(NA)
    return i + 1


@fn("INDEX")
def _index(rng, row, col=None):
    rows = _arg_range(rng).rows
    r = int(_num(row)) - 1
    c = int(_num(col)) - 1 if col is not None else 0
    if len(rows) == 1 and col is None:  # a single row: the number picks a column
        r, c = 0, r
    if r < 0 or c < 0 or r >= len(rows) or c >= len(rows[0]):
        raise _Raise(REF)
    return rows[r][c]


@fn("XLOOKUP")
def _xlookup(value, look, ret, missing=None):
    i = _match(value, _arg_range(look).flat(), 0)
    if i is None:
        if missing is not None:
            return missing
        raise _Raise(NA)
    vals = _arg_range(ret).flat()
    if i >= len(vals):
        raise _Raise(REF)
    return vals[i]


# Functions that take errors as values instead of propagating them.
ERROR_AWARE = {"IFERROR", "ISERROR", "IF"}
RANGE_ARGS = {"SUM", "PRODUCT", "AVERAGE", "MEDIAN", "MIN", "MAX", "COUNT", "COUNTA",
              "COUNTBLANK", "AND", "OR", "CONCAT", "CONCATENATE", "TEXTJOIN", "SUMIF",
              "COUNTIF", "AVERAGEIF", "VLOOKUP", "HLOOKUP", "MATCH", "INDEX", "XLOOKUP"}  # fmt: skip


class Workbook:
    """Computes a workbook's values. ``sheets`` maps sheet name to {address: raw input}."""

    MAX_RANGE = 200_000

    def __init__(self, sheets: dict[str, dict[str, str]]):
        self.raw = {name: dict(cells) for name, cells in sheets.items()}
        self.lower = {name.lower(): name for name in sheets}
        self.values: dict[tuple[str, str], object] = {}
        self.trees: dict[tuple[str, str], object] = {}
        self.busy: set[tuple[str, str]] = set()

    def compute(self) -> dict[str, dict[str, object]]:
        out: dict[str, dict[str, object]] = {}
        for sheet, cells in self.raw.items():
            out[sheet] = {a: self.value(sheet, a) for a in cells}
        return out

    def value(self, sheet: str, address: str):
        key = (sheet, address)
        if key in self.values:
            return self.values[key]
        raw = self.raw.get(sheet, {}).get(address)
        if raw is None:
            return None
        if not raw.startswith("=") or len(raw) == 1:
            v = parse_input(raw)[0]
            self.values[key] = v
            return v
        if key in self.busy:
            return CIRC
        self.busy.add(key)
        try:
            v = self.evaluate(raw[1:], sheet, key)
        finally:
            self.busy.discard(key)
        if isinstance(v, Range):
            v = v.rows[0][0] if v.rows and v.rows[0] else None
        if isinstance(v, float):
            if math.isnan(v) or math.isinf(v):
                v = NUM
            elif v.is_integer() and abs(v) < 1e15:
                v = int(v)
            else:
                v = float(f"{v:.15g}")
        self.values[key] = v
        return v

    def evaluate(self, formula: str, sheet: str, key: tuple[str, str] | None = None):
        """A formula's value on ``sheet`` (also used for one-off formulas)."""
        try:
            tree = self.trees.get(key) if key else None
            if tree is None:
                tree = parse(formula)
                if key:
                    self.trees[key] = tree
        except FormulaError:
            return NAME
        try:
            return self._eval(tree, sheet)
        except _Raise as e:
            return e.err
        except RecursionError:
            return CIRC
        except (ValueError, TypeError, OverflowError, ZeroDivisionError):
            return VALUE

    def _sheet(self, name: str | None, current: str) -> str:
        if name is None:
            return current
        found = self.lower.get(name.lower())
        if found is None:
            raise _Raise(REF)
        return found

    def _eval(self, node, sheet: str):
        kind = node[0]
        if kind in ("num", "str", "bool"):
            return node[1]
        if kind == "err":
            raise _Raise(node[1])
        if kind == "ref":
            v = self.value(self._sheet(node[1], sheet), addr(node[2], node[3]))
            if isinstance(v, Err):
                raise _Raise(v)
            return v
        if kind == "range":
            s = self._sheet(node[1], sheet)
            t, left, b, r = node[2:]
            if (b - t + 1) * (r - left + 1) > self.MAX_RANGE:
                raise _Raise(REF)
            return Range([[self.value(s, addr(row, c)) for c in range(left, r + 1)]
                          for row in range(t, b + 1)])  # fmt: skip
        if kind == "neg":
            return -_num(self._eval(node[1], sheet))
        if kind == "pct":
            return _num(self._eval(node[1], sheet)) / 100
        if kind == "bin":
            return self._binary(node[1], node[2], node[3], sheet)
        if kind == "call":
            return self._call(node[1], node[2], sheet)
        raise _Raise(VALUE)

    def _binary(self, op: str, a, b, sheet: str):
        x, y = self._scalar(a, sheet), self._scalar(b, sheet)
        if op == "&":
            return _text(x) + _text(y)
        if op in ("=", "<>", "<", ">", "<=", ">="):
            for v in (x, y):
                if isinstance(v, Err):
                    raise _Raise(v)
            x = "" if x is None and isinstance(y, str) else 0 if x is None else x
            y = "" if y is None and isinstance(x, str) else 0 if y is None else y
            if isinstance(x, bool) != isinstance(y, bool) or (
                isinstance(x, str) != isinstance(y, str)
            ):
                # Different kinds: numbers < text < booleans, as in spreadsheets.
                rank = {bool: 2, str: 1}
                c = (rank.get(type(x), 0) > rank.get(type(y), 0)) - (
                    rank.get(type(x), 0) < rank.get(type(y), 0)
                )
            else:
                c = _cmp(x, y) if not isinstance(x, bool) else (x > y) - (x < y)
            return {"=": c == 0, "<>": c != 0, "<": c < 0, ">": c > 0, "<=": c <= 0,
                    ">=": c >= 0}[op]  # fmt: skip
        p, q = _num(x), _num(y)
        if op == "+":
            return p + q
        if op == "-":
            return p - q
        if op == "*":
            return p * q
        if op == "/":
            if q == 0:
                raise _Raise(DIV0)
            return p / q
        if op == "^":
            try:
                return p**q
            except (OverflowError, ZeroDivisionError):
                raise _Raise(NUM) from None
        raise _Raise(VALUE)

    def _scalar(self, node, sheet: str):
        v = self._eval(node, sheet)
        if isinstance(v, Range):
            flat = v.flat()
            if len(flat) != 1:
                raise _Raise(VALUE)
            v = flat[0]
        return v

    def _call(self, name: str, args: list, sheet: str):
        f = FUNCTIONS.get(name)
        if f is None:
            raise _Raise(NAME)
        if name == "IF":  # only the branch taken is evaluated
            if not args or len(args) > 3:
                raise _Raise(VALUE)
            cond = self._scalar(args[0], sheet)
            if _bool(cond):
                return self._scalar(args[1], sheet) if len(args) > 1 else True
            return self._scalar(args[2], sheet) if len(args) > 2 else False
        values = []
        for a in args:
            try:
                v = self._eval(a, sheet) if name in RANGE_ARGS else self._scalar(a, sheet)
            except _Raise as e:
                if name not in ERROR_AWARE:
                    raise
                v = e.err
            values.append(v)
        try:
            return f(*values)
        except TypeError:
            raise _Raise(VALUE) from None


def compute(sheets: dict[str, dict[str, str]]) -> dict[str, dict[str, object]]:
    return Workbook(sheets).compute()


# ---- display ----


def display(value, fmt: str | None = None) -> str:
    """How a value shows in a cell, with its number format."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, Err):
        return str(value)
    if isinstance(value, int | float):
        if fmt == "percent":
            return f"{value * 100:,.2f}".rstrip("0").rstrip(".") + "%"
        if fmt == "currency":
            sign = "-" if value < 0 else ""
            return f"{sign}${abs(value):,.2f}"
        if fmt == "number":
            return f"{value:,.2f}"
        if fmt == "integer":
            return f"{value:,.0f}"
        if fmt == "date":
            try:
                return serial_date(value).isoformat()
            except (OverflowError, ValueError):
                return "#NUM!"
        if isinstance(value, float):
            return f"{value:.10g}"
        return str(value)
    return str(value)
