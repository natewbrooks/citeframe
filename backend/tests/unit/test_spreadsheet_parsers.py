"""Spreadsheet and CSV profile, row chunks and caps."""

import io
import zipfile

import pytest
from app.parsers import ParseError, parse_file
from app.settings import load_settings
from openpyxl import Workbook

SETTINGS = load_settings({})


def workbook(sheets: dict[str, list[list]]) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def refused(data, settings=SETTINGS):
    with pytest.raises(ParseError) as error:
        parse_file(data, settings)
    return error.value.code


def profile(fragments):
    return "\n".join(f.content for f in fragments if f.locator.startswith("profile"))


def test_profile_matches_hand_calculation():
    data = workbook(
        {
            "Sales": [
                ["Item", "Qty", "Note"],
                ["a", 2, "x"],
                ["b", 4, "x"],
                ["a", None, "y"],
                ["a", "n/a", None],
                ["c", 9, "x"],
            ],
            "Empty": [],
            "Other": [["Name"], ["z"], ["z"]],
        }
    )
    fragments = parse_file(data, SETTINGS)
    assert fragments[0].locator == "profile#chunk:1"
    assert all(f.kind == "spreadsheet" for f in fragments)
    text = profile(fragments)
    assert "Sheet Sales: 5 rows, 3 columns" in text
    assert "Sheet Empty: 0 rows, 0 columns" in text
    assert "Sheet Other: 2 rows, 1 columns" in text
    assert (
        "Sales | Qty: mixed (number 3, text 1), 4 values, 1 missing, "
        'min 2, max 9, sum 15, average 5, most common "n/a" (1)'
    ) in text
    assert (
        'Sales | Item: text, 5 values, 0 missing, most common "a" (3), "b" (1), "c" (1)'
        in text
    )
    assert (
        'Sales | Note: text, 4 values, 1 missing, most common "x" (3), "y" (1)' in text
    )
    assert 'Other | Name: text, 2 values, 0 missing, most common "z" (2)' in text


def test_rows_chunk_with_header_and_real_row_numbers():
    rows = [["id", "v"], *([i, f"t{i}"] for i in range(1, 46))]
    chunks = [
        f for f in parse_file(workbook({"Sheet1": rows}), SETTINGS) if "!" in f.locator
    ]
    assert [f.locator for f in chunks] == [
        "Sheet1!rows:2-21",
        "Sheet1!rows:22-41",
        "Sheet1!rows:42-46",
    ]
    assert chunks[1].content.splitlines()[:2] == ["id | v", "21 | t21"]


def test_missing_header_row_gets_generic_names():
    got = parse_file(workbook({"S": [[1, "a"], [2, "b"]]}), SETTINGS)
    assert (
        "S | column 1: number, 2 values, 0 missing, min 1, max 2, sum 3, average 1.5"
        in profile(got)
    )
    assert got[-1].locator == "S!rows:1-2"
    assert got[-1].content == "column 1 | column 2\n1 | a\n2 | b"


def test_formulas_are_never_evaluated():
    book = Workbook()
    book.active.append(["total"])
    book.active.append(["=1+1"])
    book.active.append([5])
    buffer = io.BytesIO()
    book.save(buffer)
    got = parse_file(buffer.getvalue(), SETTINGS)
    assert "min 5, max 5, sum 5" in profile(got)
    assert "=1+1" not in "".join(f.content for f in got)


def test_csv_delimiters_and_numbers():
    for delimiter in (",", ";", "\t", "|"):
        text = (
            delimiter.join(["name", "qty"])
            + "\n"
            + "\n".join(
                delimiter.join([n, q]) for n, q in [("a", "1"), ("b", "2.5"), ("c", "")]
            )
        )
        got = parse_file(text.encode(), SETTINGS)
        assert (
            "csv | qty: number, 2 values, 1 missing, min 1, max 2.5, sum 3.5, average 1.75"
            in profile(got)
        )
        assert got[-1].locator == "csv!rows:2-4"


def test_prose_with_commas_stays_text():
    prose = (
        b"Well, hello there.\nThis, though, is a sentence, with more commas, in it.\n"
    )
    assert parse_file(prose, SETTINGS)[0].locator.startswith("lines:")


def test_oversize_is_refused_not_truncated():
    rows = [["a", "b"], *([i, i] for i in range(10))]
    data = workbook({"S": rows})
    assert (
        refused(data, load_settings({"MAX_SPREADSHEET_ROWS": "5"}))
        == "spreadsheet_too_large"
    )
    assert (
        refused(data, load_settings({"MAX_SPREADSHEET_COLUMNS": "1"}))
        == "spreadsheet_too_large"
    )
    assert (
        refused(data, load_settings({"MAX_SPREADSHEET_CELLS": "10"}))
        == "spreadsheet_too_large"
    )
    csv = "a,b\n" + "1,2\n" * 10
    assert (
        refused(csv.encode(), load_settings({"MAX_SPREADSHEET_ROWS": "5"}))
        == "spreadsheet_too_large"
    )


def test_declared_dimensions_are_not_trusted():
    data = workbook({"S": [["a"], [1]]})
    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as target:
        for info in source.infolist():
            body = source.read(info.filename)
            if info.filename.startswith("xl/worksheets/"):
                body = body.replace(b'ref="A1:A2"', b'ref="A1:XFD1048576"')
            target.writestr(info.filename, body)
    assert parse_file(out.getvalue(), SETTINGS)[-1].locator == "S!rows:2-2"


def test_xlsx_zip_bomb_is_contained():
    big = workbook({"S": [["a"], *(["x" * 30_000] for _ in range(100))]})
    assert (
        refused(big, load_settings({"MAX_DECOMPRESSED_BYTES": str(1024 * 1024)}))
        == "archive_too_large"
    )
