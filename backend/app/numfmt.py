"""Custom number formats in Excel's pattern language ("#,##0.00", "0.0%", '0.0 "kg"',
"yyyy-mm-dd hh:mm", "[Red]-0.00;0.00"), so a format typed here or read from an .xlsx shows the
same way. frontend/src/numfmt.ts is the same code for the grid; both are checked against
frontend/src/numfmt-cases.json.

Supported: up to four sections (positive; negative; zero; text), digit placeholders 0 # ?,
thousands separators and scaling commas, percent, scientific notation (E+00), quoted and
escaped text, @ for the text itself, and dates and times (y m d h s, AM/PM). Colors,
conditions in brackets, fill characters (*) and fractions are left out (the rest still shows).
"""

import datetime as dt
import math
import re

MAX_PATTERN = 100
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]  # fmt: skip
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
EPOCH = dt.datetime(1899, 12, 30)
DATE_CODES = "ymdhs"


def sections(pattern: str) -> list[str]:
    out, cur, i = [], "", 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == '"':
            j = pattern.find('"', i + 1)
            j = len(pattern) - 1 if j < 0 else j
            cur += pattern[i : j + 1]
            i = j + 1
            continue
        if ch in "\\_*" and i + 1 < len(pattern):
            cur += pattern[i : i + 2]
            i += 2
            continue
        if ch == "[":
            j = pattern.find("]", i)
            j = len(pattern) - 1 if j < 0 else j
            cur += pattern[i : j + 1]
            i = j + 1
            continue
        if ch == ";":
            out.append(cur)
            cur = ""
        else:
            cur += ch
        i += 1
    out.append(cur)
    return out


def tokens(section: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    i = 0
    s = section
    while i < len(s):
        ch = s[i]
        low = ch.lower()
        if ch == '"':
            j = s.find('"', i + 1)
            j = len(s) if j < 0 else j
            out.append(("lit", s[i + 1 : j]))
            i = j + 1
        elif ch == "\\" and i + 1 < len(s):
            out.append(("lit", s[i + 1]))
            i += 2
        elif ch == "_" and i + 1 < len(s):
            out.append(("lit", " "))
            i += 2
        elif ch == "*" and i + 1 < len(s):
            i += 2
        elif ch == "[":
            j = s.find("]", i)
            i = len(s) if j < 0 else j + 1
        elif s[i : i + 7].lower() == "general":
            out.append(("general", ""))
            i += 7
        elif s[i : i + 5].upper() == "AM/PM":
            out.append(("ampm", s[i : i + 5]))
            i += 5
        elif s[i : i + 3].upper() == "A/P":
            out.append(("ap", s[i : i + 3]))
            i += 3
        elif ch in "0#?":
            out.append(("digit", ch))
            i += 1
        elif ch in ".,%@":
            out.append(({".": "dot", ",": "comma", "%": "pct", "@": "text"}[ch], ch))
            i += 1
        elif low == "e" and i + 1 < len(s) and s[i + 1] in "+-":
            out.append(("exp", s[i + 1]))
            i += 2
        elif low in DATE_CODES:
            j = i
            while j < len(s) and s[j].lower() == low:
                j += 1
            out.append(("date", low * (j - i)))
            i = j
        else:
            out.append(("lit", ch))
            i += 1
    return out


CODES = re.compile(r'"[^"]*"?|\\.|_.|\*.|\[[^\]]*\]?|general|am/pm|a/p|e[+-]', re.I)


def valid(pattern: str) -> bool:
    """Whether a pattern is one Excel takes: every letter outside quotes is a date or time
    code (y m d h s), General, AM/PM, A/P or the E of scientific notation."""
    rest = CODES.sub("", pattern or "")
    return bool((pattern or "").strip()) and not any(
        ch.isalpha() and ch.lower() not in DATE_CODES for ch in rest
    )


def is_date(pattern: str) -> bool:
    """Whether a pattern shows dates or times (so its numbers are date serials)."""
    toks = tokens(sections(pattern or "")[0])
    return any(k == "date" for k, _ in toks) and not any(k == "digit" for k, _ in toks)


def _general(v: float) -> str:
    if isinstance(v, int) or float(v).is_integer() and abs(v) < 1e15:
        return str(int(v))
    return f"{v:.10g}"


def _fixed(x: float, digits: int) -> tuple[str, str]:
    """(whole, fraction) digits of abs(x) rounded half away from zero to ``digits`` places."""
    text = f"{abs(x):.{digits + 5}f}"
    whole, _, frac = text.partition(".")
    keep, rest = frac[:digits], frac[digits:]
    number = int(whole + keep) if (whole + keep) else 0
    if rest and rest[0] >= "5":
        number += 1
    s = str(number).rjust(digits + 1, "0")
    return (s[:-digits] if digits else s), (s[-digits:] if digits else "")


def _group(digits: str) -> str:
    out = []
    for i, ch in enumerate(reversed(digits)):
        if i and i % 3 == 0:
            out.append(",")
        out.append(ch)
    return "".join(reversed(out))


def _number(v: float, toks: list[tuple[str, str]]) -> str:
    kinds = [k for k, _ in toks]
    if "digit" not in kinds:
        out = []
        for k, t in toks:
            if k == "general":
                out.append(_general(v))
            elif k == "pct":
                out.append("%")
            elif k in ("lit", "dot", "comma"):
                out.append(t)
        return "".join(out) if any(k == "general" for k in kinds) else "".join(out) or _general(v)
    first = kinds.index("digit")
    last = len(kinds) - 1 - kinds[::-1].index("digit")
    dot = next((i for i in range(first, last + 1) if kinds[i] == "dot"), None)
    exp = next((i for i, k in enumerate(kinds) if k == "exp"), None)
    end_int = dot if dot is not None else (exp if exp is not None else last + 1)
    int_ph = [i for i in range(first, end_int) if kinds[i] == "digit"]
    frac_end = exp if exp is not None else last + 1
    frac_ph = (
        [i for i in range(dot + 1, frac_end) if kinds[i] == "digit"] if dot is not None else []
    )
    exp_ph = [i for i in range(exp + 1, len(kinds)) if kinds[i] == "digit"] if exp else []
    grouping = any(kinds[i] == "comma" for i in range(first, int_ph[-1] if int_ph else first))
    scale = 0
    for start in {(int_ph[-1] + 1) if int_ph else first, last + 1}:
        j = start
        while j < len(kinds) and kinds[j] == "comma":
            scale += 1
            j += 1
    v = abs(v) * (100 ** kinds.count("pct")) / (1000**scale)
    exponent = 0
    if exp is not None:
        if v:
            exponent = math.floor(math.log10(v)) - (max(1, len(int_ph)) - 1)
            v = v / (10**exponent)
            whole, frac = _fixed(v, len(frac_ph))
            if len(whole) > max(1, len(int_ph)):
                exponent += 1
                v = v / 10
    whole, frac = _fixed(v, len(frac_ph))
    zeros = sum(1 for i in int_ph if toks[i][1] == "0")
    if whole == "0" and zeros == 0:
        whole = ""
    whole = whole.rjust(zeros, "0")
    frac_chars = list(frac)
    for n in range(len(frac_ph) - 1, -1, -1):
        mark = toks[frac_ph[n]][1]
        if frac_chars[n] != "0" or mark == "0":
            break
        frac_chars[n] = " " if mark == "?" else ""
    fill: dict[int, str] = {}
    if grouping:
        block = _group(whole) if whole else ""
        for i in int_ph:
            fill[i] = ""
        if int_ph:
            fill[int_ph[0]] = block
    else:
        rest = whole
        for i in reversed(int_ph):
            mark = toks[i][1]
            if rest:
                fill[i], rest = rest[-1], rest[:-1]
            else:
                fill[i] = "0" if mark == "0" else (" " if mark == "?" else "")
        if int_ph and rest:
            fill[int_ph[0]] = rest + fill[int_ph[0]]
    for n, i in enumerate(frac_ph):
        fill[i] = frac_chars[n]
    if exp is not None:
        digits = str(abs(exponent)).rjust(sum(1 for i in exp_ph if toks[i][1] == "0"), "0")
        for i in exp_ph:
            fill[i] = ""
        if exp_ph:
            fill[exp_ph[0]] = digits
    out = []
    for i, (k, t) in enumerate(toks):
        if i in fill:
            out.append(fill[i])
        elif k == "dot":
            out.append("." if i == dot else t)
        elif k == "comma":
            continue
        elif k == "pct":
            out.append("%")
        elif k == "exp":
            sign = "-" if exponent < 0 else ("+" if t == "+" else "")
            out.append("E" + sign)
        elif k == "general":
            out.append(_general(v))
        elif k in ("lit", "date", "ampm", "ap"):
            out.append(t)
    return "".join(out)


def _date(v: float, toks: list[tuple[str, str]]) -> str:
    if v < 0 or v >= 2958466:
        return "#NUM!"
    moment = EPOCH + dt.timedelta(days=int(v), seconds=round((v - int(v)) * 86400))
    twelve = any(k in ("ampm", "ap") for k, _ in toks)
    codes = [i for i, (k, _) in enumerate(toks) if k == "date"]
    out = []
    for i, (k, t) in enumerate(toks):
        if k == "date":
            n = len(t)
            pos = codes.index(i)
            prev = toks[codes[pos - 1]][1][0] if pos > 0 else ""
            nxt = toks[codes[pos + 1]][1][0] if pos + 1 < len(codes) else ""
            if t[0] == "y":
                out.append(str(moment.year)[-2:] if n <= 2 else str(moment.year))
            elif t[0] == "m" and n <= 2 and (prev == "h" or nxt == "s"):
                out.append(str(moment.minute).rjust(n, "0"))
            elif t[0] == "m":
                name = MONTHS[moment.month - 1]
                out.append(
                    str(moment.month).rjust(n, "0")
                    if n <= 2
                    else name[:3]
                    if n == 3
                    else name
                    if n == 4
                    else name[0]
                )
            elif t[0] == "d":
                name = DAYS[moment.weekday()]
                day = str(moment.day).rjust(n, "0")
                out.append(day if n <= 2 else name[:3] if n == 3 else name)
            elif t[0] == "h":
                h = (moment.hour % 12 or 12) if twelve else moment.hour
                out.append(str(h).rjust(min(n, 2), "0"))
            else:
                out.append(str(moment.second).rjust(min(n, 2), "0"))
        elif k == "ampm":
            out.append("AM" if moment.hour < 12 else "PM")
        elif k == "ap":
            out.append("A" if moment.hour < 12 else "P")
        elif k == "general":
            out.append(_general(v))
        elif k != "text":
            out.append(t)
    return "".join(out)


def render(value, pattern: str) -> str:
    """How a value shows with a custom pattern."""
    secs = sections(pattern or "General")
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, str):
        if len(secs) >= 4:
            sec = secs[3]
        elif "@" in secs[0] and len(secs) == 1:
            sec = secs[0]
        else:
            return value
        return "".join(value if k == "text" else t for k, t in tokens(sec) if k in ("lit", "text"))
    v = float(value)
    sign = ""
    if v < 0 and len(secs) >= 2 and secs[1].strip():
        sec = secs[1]
    elif v == 0 and len(secs) >= 3:
        sec = secs[2]
    else:
        sec = secs[0]
        sign = "-" if v < 0 else ""
    toks = tokens(sec)
    if any(k == "date" for k, _ in toks) and not any(k == "digit" for k, _ in toks):
        return _date(v if not sign else -v, toks) if not sign else "#NUM!"
    text = _number(v, toks)
    if sign and any(ch.isdigit() and ch != "0" for ch in text):
        return "-" + text
    return text
