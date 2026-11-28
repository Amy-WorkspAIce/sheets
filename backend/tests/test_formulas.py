"""The formula engine on its own."""

import pytest

from app.formulas import compute, display, parse_input, parse_range


def calc(cells: dict[str, str], sheet: str = "Sheet1", extra: dict | None = None) -> dict:
    return compute({sheet: cells, **(extra or {})})[sheet]


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("=1+2*3", 7),
        ("=(1+2)*3", 9),
        ("=2^3^2", 512),
        ("=-2^2", 4),
        ("=10/4", 2.5),
        ("=50%", 0.5),
        ("=1/0", "#DIV/0!"),
        ('="a"&"b"&1', "ab1"),
        ("=1<2", True),
        ('="B"="b"', True),
        ("=SUM(1,2,3)", 6),
        ("=ROUND(2.345, 2)", 2.35),
        ("=ROUND(-2.5, 0)", -3),
        ("=ROUNDUP(2.01, 0)", 3),
        ("=ROUNDDOWN(2.99, 0)", 2),
        ('=IF(1>2,"yes","no")', "no"),
        ("=IF(TRUE, 1)", 1),
        ("=AND(TRUE, 1>0)", True),
        ('=UPPER(LEFT("hello", 3))', "HEL"),
        ('=MID("spreadsheet", 7, 5)', "sheet"),
        ('=LEN(TRIM("  a  b "))', 3),
        ("=MOD(10, 3)", 1),
        ("=SQRT(-1)", "#NUM!"),
        ("=NOPE(1)", "#NAME?"),
        ("=1+", "#NAME?"),
        ("=IFERROR(1/0, 0)", 0),
        ("=ISERROR(1/0)", True),
        ("=YEAR(DATE(2026, 14, 1))", 2027),
        ('=TEXTJOIN(", ", TRUE, "a", "", "b")', "a, b"),
    ],
)
def test_expressions(formula, expected):
    assert calc({"A1": formula})["A1"] == expected


def test_references_and_ranges():
    v = calc({
        "A1": "10", "A2": "20", "A3": "x", "A4": "",
        "B1": "=A1*2", "B2": "=SUM(A1:A4)", "B3": "=AVERAGE(A1:A3)", "B4": "=COUNT(A1:A4)",
        "B5": "=COUNTA(A1:A4)", "B6": "=MAX($A$1:A2)", "B7": "=A3+1", "B8": "=B1+B2",
        "B9": "=A99+1",
    })  # fmt: skip
    assert v["B1"] == 20 and v["B2"] == 30 and v["B3"] == 15 and v["B4"] == 2
    assert v["B5"] == 3 and v["B6"] == 20 and v["B7"] == "#VALUE!" and v["B8"] == 50
    assert v["B9"] == 1  # empty cells count as 0


def test_errors_spread_and_cycles():
    v = calc({"A1": "=1/0", "A2": "=A1+1", "B1": "=B2", "B2": "=B1", "C1": "=C1+1"})
    assert v["A2"] == "#DIV/0!"
    assert v["B1"] == "#CIRC!" or v["B2"] == "#CIRC!"
    assert v["C1"] == "#CIRC!"


def test_other_sheets():
    v = compute({
        "Sheet1": {"A1": "=Data!A1*2", "A2": "='My Data'!B2", "A3": "=Nope!A1"},
        "Data": {"A1": "21"},
        "My Data": {"B2": "hi"},
    })["Sheet1"]  # fmt: skip
    assert v == {"A1": 42, "A2": "hi", "A3": "#REF!"}


def test_conditional_and_lookup():
    v = calc({
        "A1": "apple", "A2": "banana", "A3": "apricot", "B1": "3", "B2": "5", "B3": "7",
        "C1": '=SUMIF(A1:A3, "ap*", B1:B3)', "C2": '=COUNTIF(B1:B3, ">4")',
        "C3": '=AVERAGEIF(A1:A3, "<>banana", B1:B3)', "C4": '=VLOOKUP("banana", A1:B3, 2, FALSE)',
        "C5": '=INDEX(B1:B3, MATCH("apricot", A1:A3, 0))', "C6": '=XLOOKUP("kiwi", A1:A3, B1:B3, "none")',
        "C7": '=VLOOKUP("kiwi", A1:B3, 2, FALSE)', "C8": "=VLOOKUP(6, B1:B3, 1)",
    })  # fmt: skip
    assert v["C1"] == 10 and v["C2"] == 2 and v["C3"] == 5 and v["C4"] == 5
    assert v["C5"] == 7 and v["C6"] == "none" and v["C7"] == "#N/A" and v["C8"] == 5


def test_inputs():
    assert parse_input("1,234.5") == (1234.5, None)
    assert parse_input("12%") == (0.12, "percent")
    assert parse_input("$5") == (5, "currency")
    assert parse_input("TRUE") == (True, None)
    assert parse_input("2026-11-27")[1] == "date"
    assert parse_input("hello") == ("hello", None)
    assert parse_input("1.2.3") == ("1.2.3", None)
    assert display(0.125, "percent") == "12.5%"
    assert display(-1234.5, "currency") == "-$1,234.50"
    assert display(parse_input("2026-11-27")[0], "date") == "2026-11-27"
    assert display(1 / 3) == "0.3333333333"
    assert parse_range("C5:A1") == (0, 0, 4, 2)
