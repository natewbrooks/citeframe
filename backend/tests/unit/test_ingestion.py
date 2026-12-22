"""Spool, hash and content-based type checks."""

import hashlib
import io
import zipfile

import pytest
from app.errors import ApiError
from app.ingestion import check_content, spool_upload


def zipped(*names):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(name, "x")
    return buffer.getvalue()


def test_spool_hashes_and_bounds():
    spool, digest, size = spool_upload(io.BytesIO(b"abc" * 100), 300)
    assert (digest, size) == (hashlib.sha256(b"abc" * 100).hexdigest(), 300)
    with pytest.raises(ApiError) as error:
        spool_upload(io.BytesIO(b"x" * 301), 300)
    assert error.value.status_code == 413


@pytest.mark.parametrize(
    "kind,data",
    [
        ("pdf", b"%PDF-1.7\n"),
        ("word", zipped("word/document.xml")),
        ("spreadsheet", zipped("xl/workbook.xml")),
        ("inventory_xlsx", zipped("xl/workbook.xml")),
        ("text", "caf\u00e9".encode()),
        ("network_xml", b"\xef\xbb\xbf<?xml version='1.0'?><a/>"),
        ("findings_json", b' {"findings": []}'),
        ("policy_yaml", b"rules: {}\n"),
    ],
)
def test_accepts_matching_content(kind, data):
    check_content(io.BytesIO(data), kind, 100)


@pytest.mark.parametrize(
    "kind,data",
    [
        ("pdf", b"MZ\x90\x00"),
        ("pdf", zipped("word/document.xml")),
        ("word", zipped("xl/workbook.xml")),
        ("spreadsheet", b"%PDF-1.7"),
        ("word", zipped(*(f"f{i}" for i in range(101)), "word/document.xml")),
        ("text", b"a\x00b"),
        ("text", b"\xff\xfe"),
        ("network_xml", b"{}"),
        ("findings_json", b"<a/>"),
        ("policy_yaml", b"\xc3("),
    ],
)
def test_rejects_mismatched_content(kind, data):
    with pytest.raises(ApiError) as error:
        check_content(io.BytesIO(data), kind, 100)
    assert error.value.code == "invalid_content"
