"""Charts that live on a sheet: their data comes from a range, and they are drawn (as PNG,
with amy_common.charts) when the grid asks for them.

Images can't send the API key, so a chart's address carries a signature instead:
``/charts/<workbook>/<chart>/<sig>.png`` where ``sig`` is an HMAC of the workbook and chart
ids under the app's key. The picture is drawn from the current data on each request; an ETag
of the data lets browsers keep their copy until it changes, and a small cache keeps the last
pictures drawn.
"""

import hashlib
import hmac
import json
from collections import OrderedDict

from amy_common import charts

from app.formulas import addr
from app.structure import parse_range_text

CACHE_SIZE = 64
_cache: OrderedDict[str, bytes] = OrderedDict()


def signature(key: str, wb_id: str, chart_id: str) -> str:
    return hmac.new(key.encode(), f"{wb_id}:{chart_id}".encode(), hashlib.sha256).hexdigest()[:32]


def src(key: str, wb_id: str, chart_id: str) -> str:
    return f"/charts/{wb_id}/{chart_id}/{signature(key, wb_id, chart_id)}.png"


def _num(v) -> float:
    if isinstance(v, bool) or not isinstance(v, int | float):
        return 0.0
    return float(v)


def _label(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def data(spec: dict, values: dict) -> tuple[list[str], list[dict]]:
    """(labels, series) for a chart, read from its range. With series in columns, the first
    row names the series (when ``header``) and a first column holding text gives the labels;
    with series in rows it's the same, turned 90 degrees."""
    rng = parse_range_text(spec["range"])
    if rng is None:
        return [], []
    top, left, bottom, right = rng
    grid = [
        [values.get(addr(r, c)) for c in range(left, right + 1)] for r in range(top, bottom + 1)
    ]
    if spec.get("series_in") == "rows":
        grid = [list(col) for col in zip(*grid, strict=True)]
    names = None
    if spec.get("header", True) and len(grid) > 1:
        names, grid = grid[0], grid[1:]
    labels_col = (
        bool(grid)
        and len(grid[0]) > 1
        and any(isinstance(row[0], str) and row[0] != "" for row in grid)
    )
    labels = (
        [_label(row[0]) for row in grid] if labels_col else [str(i + 1) for i in range(len(grid))]
    )
    first = 1 if labels_col else 0
    series = []
    for j in range(first, len(grid[0]) if grid else 0):
        name = _label(names[j]) if names else f"Series {j - first + 1}"
        series.append(
            {"name": name or f"Series {j - first + 1}", "values": [_num(row[j]) for row in grid]}
        )
    return labels, series


def etag(spec: dict, values: dict) -> str:
    labels, series = data(spec, values)
    blob = json.dumps([spec, labels, series], sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


def png(spec: dict, values: dict, tag: str) -> bytes:
    if tag in _cache:
        _cache.move_to_end(tag)
        return _cache[tag]
    labels, series = data(spec, values)
    w, h = spec.get("width", 520) / 100, spec.get("height", 320) / 100
    if not series or not labels:
        out = charts.render_message(f"No data in {spec['range']} yet.", w, h)
    else:
        try:
            out = charts.render(spec["type"], labels, series[:1] if spec["type"] == "pie" else series,
                                title=spec.get("title") or "", width=w, height=h)  # fmt: skip
        except charts.ChartError as exc:
            out = charts.render_message(str(exc), w, h)
    _cache[tag] = out
    while len(_cache) > CACHE_SIZE:
        _cache.popitem(last=False)
    return out
