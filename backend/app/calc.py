"""Computed values kept between edits, so a change recomputes only what depends on it.

A ``State`` holds one workbook version's formula engine (values and parsed formulas) and a
map of who depends on whom: single references by cell, ranges by column. After an edit, the
cells whose input changed are found by comparing the old and new inputs (whatever the
operation was), and only they and everything that depends on them, directly or through other
formulas, are computed again (NOW and TODAY every time). Edits that move many cells (sorting,
inserting rows), renamed, added or removed sheets, a new day, and circular references (whose
values depend on the order cells are computed in) compute the whole workbook instead.

The last few workbooks are kept by id and version; anything else is computed in full.
"""

import bisect
import datetime as dt
import threading
from collections import OrderedDict, defaultdict

from app import formulas
from app.formulas import addr, parse_ref

CACHED = 8
WIDE = 64
FULL_SHARE = 4
VOLATILE = {"NOW", "TODAY"}

Key = tuple[str, str]


def _refs(node, sheet: str, lower: dict[str, str], out: list) -> None:
    kind = node[0]
    if kind == "ref":
        s = lower.get(node[1].lower()) if node[1] else sheet
        if s:
            out.append((s, node[2], node[3], node[2], node[3]))
    elif kind == "range":
        s = lower.get(node[1].lower()) if node[1] else sheet
        if s:
            out.append((s, *node[2:]))
    elif kind in ("neg", "pct"):
        _refs(node[1], sheet, lower, out)
    elif kind == "bin":
        _refs(node[2], sheet, lower, out)
        _refs(node[3], sheet, lower, out)
    elif kind == "call":
        if node[1] in VOLATILE:
            out.append(None)
        for a in node[2]:
            _refs(a, sheet, lower, out)


class Graph:
    """Which formulas read which cells."""

    def __init__(self):
        self.points: dict[Key, set[Key]] = defaultdict(set)
        self.columns: dict[tuple[str, int], dict[Key, list[tuple[int, int]]]] = defaultdict(dict)
        self.wide: dict[str, dict[Key, list[tuple[int, int, int, int]]]] = defaultdict(dict)
        self.reads: dict[Key, list[tuple]] = {}

    def put(self, key: Key, refs: list[tuple]) -> None:
        self.drop(key)
        if not refs:
            return
        self.reads[key] = refs
        for s, t, left, b, r in refs:
            if (t, left) == (b, r):
                self.points[(s, addr(t, left))].add(key)
            elif r - left + 1 > WIDE:
                self.wide[s].setdefault(key, []).append((t, left, b, r))
            else:
                for c in range(left, r + 1):
                    self.columns[(s, c)].setdefault(key, []).append((t, b))

    def drop(self, key: Key) -> None:
        for s, t, left, b, r in self.reads.pop(key, ()):
            if (t, left) == (b, r):
                self.points.get((s, addr(t, left)), set()).discard(key)
            elif r - left + 1 > WIDE:
                self.wide[s].pop(key, None)
            else:
                for c in range(left, r + 1):
                    self.columns[(s, c)].pop(key, None)

    def readers(self, changed: set[Key]) -> set[Key]:
        """Formulas that read any of ``changed`` directly."""
        out: set[Key] = set()
        rows_by_col: dict[tuple[str, int], list[int]] = defaultdict(list)
        cells_by_sheet: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for key in changed:
            out |= self.points.get(key, set())
            p = parse_ref(key[1])
            if p:
                rows_by_col[(key[0], p[1])].append(p[0])
                cells_by_sheet[key[0]].append(p)
        for col, rows in rows_by_col.items():
            readers = self.columns.get(col)
            if not readers:
                continue
            rows.sort()
            for key, spans in readers.items():
                if key in out:
                    continue
                for t, b in spans:
                    i = bisect.bisect_left(rows, t)
                    if i < len(rows) and rows[i] <= b:
                        out.add(key)
                        break
        for sheet, cells in cells_by_sheet.items():
            for key, boxes in self.wide.get(sheet, {}).items():
                if key not in out and any(
                    t <= r <= b and left <= c <= right
                    for t, left, b, right in boxes
                    for r, c in cells
                ):
                    out.add(key)
        return out


class State:
    """One workbook version's computed values and dependency map."""

    def __init__(self, data: dict):
        self.ids = [(s["id"], s["name"]) for s in data["sheets"]]
        self.id_of = {name: sid for sid, name in self.ids}
        self.engine = formulas.Workbook({s["name"]: s["cells"] for s in data["sheets"]})
        self.day = dt.date.today()
        self.out: dict[str, dict[str, object]] = {}
        self.graph = Graph()
        self.volatile: set[Key] = set()
        self.changed: dict[str, dict[str, object]] | None = None
        for name, cells in self.engine.compute().items():
            self.out[self.id_of[name]] = cells
        for (sheet, a), raw in self._formulas():
            self._track(sheet, a, raw)

    def _formulas(self):
        for sheet, cells in self.engine.raw.items():
            for a, raw in cells.items():
                if raw.startswith("=") and len(raw) > 1:
                    yield (sheet, a), raw

    def _track(self, sheet: str, a: str, raw: str) -> None:
        tree = self.engine.trees.get((sheet, a))
        if tree is None:
            try:
                tree = formulas.parse(raw[1:])
            except formulas.FormulaError:
                self.graph.drop((sheet, a))
                return
        refs: list = []
        _refs(tree, sheet, self.engine.lower, refs)
        if None in refs:
            self.volatile.add((sheet, a))
        self.graph.put((sheet, a), [r for r in refs if r is not None])

    def advance(self, data: dict) -> bool:
        """Move to ``data`` (the next version), computing only what changed. False when the
        change is too big for that, and the workbook should be computed in full."""
        if [(s["id"], s["name"]) for s in data["sheets"]] != self.ids:
            return False
        if dt.date.today() != self.day or self.engine.looped:
            return False
        changed: set[Key] = set()
        total = 0
        for s in data["sheets"]:
            old, new = self.engine.raw[s["name"]], s["cells"]
            total += len(new)
            changed.update((s["name"], a) for a, v in new.items() if old.get(a) != v)
            changed.update((s["name"], a) for a in old if a not in new)
        if len(changed) > max(500, total // FULL_SHARE):
            return False
        for sheet, a in changed:
            raw = data["sheets"][self._index(sheet)]["cells"].get(a)
            self.engine.trees.pop((sheet, a), None)
            self.volatile.discard((sheet, a))
            if raw is None:
                self.engine.raw[sheet].pop(a, None)
                self.graph.drop((sheet, a))
            else:
                self.engine.raw[sheet][a] = raw
                if raw.startswith("=") and len(raw) > 1:
                    self._track(sheet, a, raw)
                else:
                    self.graph.drop((sheet, a))
        dirty = changed | self.volatile
        frontier = set(dirty)
        while frontier:
            frontier = self.graph.readers(frontier) - dirty
            dirty |= frontier
        for key in dirty:
            self.engine.values.pop(key, None)
        delta: dict[str, dict[str, object]] = defaultdict(dict)
        for sheet, a in dirty:
            sid = self.id_of[sheet]
            if a in self.engine.raw[sheet]:
                v = self.engine.value(sheet, a)
                self.out[sid][a] = v
            else:
                v = None
                self.out[sid].pop(a, None)
            delta[sid][a] = v
        if self.engine.looped:
            return False
        self.changed = dict(delta)
        return True

    def _index(self, sheet: str) -> int:
        return next(i for i, (_sid, name) in enumerate(self.ids) if name == sheet)

    def values(self) -> dict[str, dict[str, object]]:
        return {sid: dict(cells) for sid, cells in self.out.items()}


_states: OrderedDict[str, tuple[int, State]] = OrderedDict()
_lock = threading.Lock()


def _keep(wb_id: str, version: int, state: State) -> None:
    _states[wb_id] = (version, state)
    _states.move_to_end(wb_id)
    while len(_states) > CACHED:
        _states.popitem(last=False)


def state(wb: dict) -> State:
    """The computed state for a stored workbook (its id and version), cached."""
    with _lock:
        hit = _states.get(wb["id"])
        if hit and hit[0] == wb["version"] and hit[1].day == dt.date.today():
            _states.move_to_end(wb["id"])
            return hit[1]
    fresh = State(wb["data"])
    with _lock:
        _keep(wb["id"], wb["version"], fresh)
    return fresh


def values(wb: dict) -> dict[str, dict[str, object]]:
    """Every filled cell's computed value, by sheet id, for a stored workbook."""
    return state(wb).values()


def advance(wb_id: str, old_version: int, wb: dict) -> dict[str, dict[str, object]] | None:
    """After an edit from ``old_version`` to ``wb``: the values that changed, by sheet id
    (None for a cell that is now empty), or None when the workbook was computed in full."""
    with _lock:
        hit = _states.pop(wb_id, None)
    if hit and hit[0] == old_version and hit[1].advance(wb["data"]):
        with _lock:
            _keep(wb_id, wb["version"], hit[1])
        return hit[1].changed
    state(wb)
    return None


def forget(wb_id: str) -> None:
    with _lock:
        _states.pop(wb_id, None)
