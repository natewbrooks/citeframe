"""PDF parser, shared text cleaning and the bounded child."""

import pytest
from app.parsers import ParseError, chunk_spans, limits_from, parse_file
from app.security import clean_text
from app.settings import load_settings
from tests.pdfs import make_pdf

CHUNKS = {"CHUNK_CHARS": "100", "CHUNK_OVERLAP_CHARS": "20"}
SETTINGS = load_settings(CHUNKS)


def error_code(data, settings=SETTINGS):
    with pytest.raises(ParseError) as error:
        parse_file("pdf", data, settings)
    return error.value.code


def test_clean_text_removes_nul_and_replaces_surrogates():
    assert clean_text("a\x00b\ud800c") == "ab\ufffdc"
    assert clean_text("caf\u00e9") == "caf\u00e9"


def test_pages_become_page_local_chunks():
    words = " ".join(f"w{i:02}" for i in range(60))
    fragments = parse_file("pdf", make_pdf(["first page", words]), SETTINGS)
    assert [f.locator for f in fragments][:2] == ["page:1#chunk:1", "page:2#chunk:1"]
    assert all(f.kind == "pdf" for f in fragments)
    assert fragments[0].content == "first page"
    assert {f.locator.split("#")[0] for f in fragments} == {"page:1", "page:2"}
    assert "page:2#chunk:3" in [f.locator for f in fragments]


def test_chunk_spans_overlap_and_cover():
    spans = list(chunk_spans("x" * 250, limits_from(SETTINGS)))
    assert spans == [(0, 100), (80, 180), (160, 250)]
    assert list(chunk_spans("x" * 100, limits_from(SETTINGS))) == [(0, 100)]


def test_page_char_and_chunk_caps_reject():
    pages = make_pdf(["a", "b", "c"])
    assert error_code(pages, load_settings({"MAX_PDF_PAGES": "2"})) == "too_many_pages"
    text = make_pdf(["x" * 50])
    assert (
        error_code(text, load_settings({"MAX_EXTRACTED_CHARS": "40"}))
        == "too_much_text"
    )
    many = make_pdf(["x" * 150])
    assert (
        error_code(many, load_settings({**CHUNKS, "MAX_DOCUMENT_CHUNKS": "1"}))
        == "too_many_chunks"
    )


def test_unreadable_pdfs_are_refused():
    assert error_code(make_pdf([""])) == "no_text_layer"
    assert error_code(make_pdf(["secret"], encrypted=True)) == "encrypted"
    assert error_code(b"%PDF-1.4 garbage") == "invalid_file"


def test_timeout_is_a_parse_error():
    settings = SETTINGS.model_copy(update={"parser_timeout_seconds": 0.001})
    with pytest.raises(ParseError) as error:
        parse_file("pdf", make_pdf(["a"]), settings)
    assert error.value.code == "parse_timeout"
