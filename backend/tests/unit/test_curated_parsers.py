"""Strict curated sample parsers: inventory workbook."""

import io
import zipfile
from pathlib import Path

import pytest
from app.curated import normalize_key, parse_curated, parse_inventory
from app.parsers import ParseError, limits_from
from app.settings import load_settings
from openpyxl import Workbook

FIXTURES = Path(__file__).parents[3] / "fixtures"
SETTINGS = load_settings({})
LIMITS = limits_from(SETTINGS)
HEADER = ["hostname", "environment", "owner", "os"]
ROW = [" web-01 ", "production", " Ops ", "Linux"]


def workbook(rows, sheet="Assets", extra=None) -> bytes:
    book = Workbook()
    book.active.title = sheet
    for row in rows:
        book.active.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    if extra:
        with zipfile.ZipFile(buffer, "a") as archive:
            for name, body in extra.items():
                archive.writestr(name, body)
    return buffer.getvalue()


def code(data, limits=LIMITS):
    with pytest.raises(ParseError) as error:
        parse_inventory(data, limits)
    return error.value.code


def test_fixture_parses_with_row_provenance():
    result = parse_curated(
        "inventory_xlsx", (FIXTURES / "inventory.xlsx").read_bytes(), SETTINGS
    )
    assert [r["hostname"] for r in result.records] == [
        "WEB-01",
        "DB-01",
        "API-01",
        "DEV-01",
    ]
    assert [f.locator for f in result.fragments] == [
        f"Assets!row:{n}" for n in (2, 3, 4, 5)
    ]
    assert result.fragments[0].kind == "inventory_row"


def test_values_are_trimmed_and_hostname_uppercased():
    record = parse_inventory(workbook([HEADER, ROW]), LIMITS).records[0]
    assert record == {
        "hostname": "WEB-01",
        "environment": "production",
        "owner": "Ops",
        "os": "Linux",
    }


def test_duplicate_host_fixture_is_rejected():
    data = (FIXTURES / "invalid/duplicate-host.xlsx").read_bytes()
    assert code(data) == "duplicate_record"


@pytest.mark.parametrize(
    "rows",
    [
        [HEADER[:3], ROW[:3]],
        [[*HEADER, "extra"], [*ROW, "x"]],
        [["hostname", "hostname", "owner", "os"], ROW],
        [HEADER[::-1], ROW],
        [],
    ],
)
def test_bad_headers_are_rejected(rows):
    assert code(workbook(rows)) == "invalid_schema"


def test_missing_sheet_is_rejected():
    assert code(workbook([HEADER, ROW], sheet="Other")) == "invalid_schema"


@pytest.mark.parametrize(
    "row",
    [
        ["bad host", "production", "Ops", "Linux"],
        ["-web", "production", "Ops", "Linux"],
        ["WEB-01", "prod", "Ops", "Linux"],
        ["WEB-01", "production", "  ", "Linux"],
        ["WEB-01", "production", "Ops", 5],
        ["WEB-01", "production", "Ops", "x" * 201],
        ["WEB-01", "production", "Ops"],
        ["WEB-01", "production", "Ops", "=1+1"],
    ],
)
def test_invalid_rows_are_rejected_with_locator(row):
    data = workbook([HEADER, ROW[:1] + ["staging", "a", "b"], row])
    with pytest.raises(ParseError) as error:
        parse_inventory(data, LIMITS)
    assert error.value.message.startswith("Assets!row:3")


def test_no_rows_is_rejected():
    assert code(workbook([HEADER])) == "empty"


def test_macros_and_external_links_are_refused():
    for part in ("xl/vbaProject.bin", "xl/externalLinks/externalLink1.xml"):
        assert code(workbook([HEADER, ROW], extra={part: b"x"})) == "unsafe_workbook"


def test_expanded_size_and_row_caps():
    data = workbook([HEADER, ROW, ["DB-01", "test", "Ops", "Linux"]])
    assert code(data, {**LIMITS, "max_decompressed_bytes": 1000}) == "archive_too_large"
    assert code(data, {**LIMITS, "max_spreadsheet_rows": 2}) == "spreadsheet_too_large"


def test_normalize_key_rules():
    assert normalize_key(" a-1.b ", "hostname", "x") == "A-1.B"
    assert normalize_key("f-001", "finding_code", "x") == "F-001"
    for bad in ("", "  ", "-a", "a b", "a" * 254, None, 5):
        with pytest.raises(ParseError):
            normalize_key(bad, "hostname", "x")
    with pytest.raises(ParseError):
        normalize_key("a" * 101, "finding_code", "x")
