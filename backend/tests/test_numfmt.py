"""Custom number formats show the same on the server as in the grid: both read the same cases
(frontend/src/numfmt-cases.json; the frontend checks them with scripts/numfmt-check.ts)."""

import json
from pathlib import Path

import pytest

from app import numfmt

CASES = json.loads(
    (Path(__file__).parents[2] / "frontend" / "src" / "numfmt-cases.json").read_text("utf-8")
)


@pytest.mark.parametrize(("value", "pattern", "shown"), CASES)
def test_patterns_show_like_excel(value, pattern, shown):
    assert numfmt.render(value, pattern) == shown


def test_only_patterns_excel_takes_are_valid():
    assert numfmt.valid('#,##0.0 "kg"') and numfmt.valid("d mmm yyyy h:mm AM/PM")
    assert not numfmt.valid("fancy") and not numfmt.valid("") and not numfmt.valid("0 kg")
    assert numfmt.is_date("yyyy-mm-dd") and not numfmt.is_date("0.00")
