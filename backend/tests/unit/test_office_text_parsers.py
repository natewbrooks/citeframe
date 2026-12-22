"""Content sniffing, Word, PowerPoint and text parsing, refusals and containment."""

import io
import zipfile

import pytest
from app.parsers import ParseError, parse_file
from app.settings import load_settings

SETTINGS = load_settings({})
NS_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
NS_A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'


def zipped(parts: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in parts.items():
            archive.writestr(name, body)
    return buffer.getvalue()


def para(text, style=None):
    props = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{props}<w:r><w:t>{text}</w:t></w:r></w:p>"


def docx(body: str, prefix: str = "") -> bytes:
    return zipped(
        {
            "word/document.xml": f"{prefix}<w:document {NS_W}><w:body>{body}</w:body></w:document>"
        }
    )


def pptx(slides: dict[int, str]) -> bytes:
    parts = {"ppt/presentation.xml": "<p/>"}
    for number, text in slides.items():
        parts[f"ppt/slides/slide{number}.xml"] = (
            f"<s {NS_A}><a:p><a:r><a:t>{text}</a:t></a:r></a:p></s>"
        )
    return zipped(parts)


def refused(data, settings=SETTINGS):
    with pytest.raises(ParseError) as error:
        parse_file(data, settings)
    return error.value


def test_docx_sections_follow_headings_and_tables():
    table = (
        "<w:tbl><w:tr><w:tc>"
        + para("a")
        + "</w:tc><w:tc>"
        + para("b")
        + "</w:tc></w:tr></w:tbl>"
    )
    data = docx(
        para("intro")
        + para("Title one", "Heading1")
        + para("body")
        + table
        + para("Two", "Heading2")
        + para("more")
    )
    got = [(f.kind, f.locator, f.content) for f in parse_file(data, SETTINGS)]
    assert got == [
        ("word", "section:1#chunk:1", "intro"),
        ("word", "section:2#chunk:1", "Title one\nbody\na | b"),
        ("word", "section:3#chunk:1", "Two\nmore"),
    ]


def test_pptx_slides_in_numeric_order():
    got = parse_file(pptx({10: "ten", 2: "two", 3: ""}), SETTINGS)
    assert [(f.kind, f.locator, f.content) for f in got] == [
        ("text", "slide:2#chunk:1", "two"),
        ("text", "slide:10#chunk:1", "ten"),
    ]


def test_text_line_ranges_and_encodings():
    lines = "\n".join(f"line {i:03}" for i in range(1, 400))
    got = parse_file(lines.encode(), SETTINGS)
    assert got[0].locator == "lines:1-" + str(got[0].content.count("\n") + 1)
    assert all(f.kind == "text" and f.locator.startswith("lines:") for f in got)
    assert len({f.locator for f in got}) == len(got)
    assert (
        parse_file("h\u00e9llo".encode("utf-16"), SETTINGS)[0].content == "h\u00e9llo"
    )
    assert (
        parse_file(b"\xef\xbb\xbf<html>x</html>", SETTINGS)[0].content
        == "<html>x</html>"
    )


def test_single_long_line_keeps_unique_locators():
    got = parse_file(b"x" * 3000, SETTINGS)
    assert len(got) > 1 and len({f.locator for f in got}) == len(got)


def test_markup_is_plain_text():
    html = b"<script>alert(1)</script><a href='http://x'>y</a>"
    assert parse_file(html, SETTINGS)[0].content == html.decode()


OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ENCRYPTED_ZIP = bytearray(zipped({"a.txt": "x"}))
ENCRYPTED_ZIP[6] |= 1
ENCRYPTED_ZIP[ENCRYPTED_ZIP.rfind(b"PK\x01\x02") + 8] |= 1


@pytest.mark.parametrize(
    "data,code",
    [
        (b"\x89PNG\r\n\x1a\n....", "unsupported_image"),
        (b"\xff\xd8\xff\xe0....", "unsupported_image"),
        (b"\x1f\x8b\x08....", "unsupported_archive"),
        (zipped({"a.txt": "x"}), "unsupported_archive"),
        (zipped({"word/other.xml": "x"}), "unsupported_archive"),
        (b"\x7fELF\x02\x01", "unsupported_program"),
        (b"MZ\x90\x00", "unsupported_program"),
        (OLE + b"\x00" * 64, "unsupported_legacy_office"),
        (OLE + "EncryptedPackage".encode("utf-16le"), "encrypted"),
        (bytes(ENCRYPTED_ZIP), "encrypted"),
        (b"caf\xe9", "unsupported_encoding"),
        (b"ab\x00cd", "unsupported_binary"),
        (b"  \n", "empty"),
        (b"PK\x03\x04junk", "invalid_file"),
    ],
)
def test_refusals_by_content(data, code):
    assert refused(data).code == code


def test_zip_bomb_is_contained():
    bomb = docx("<w:p><w:r><w:t>" + "a" * 3_000_000 + "</w:t></w:r></w:p>")
    assert len(bomb) < 20_000
    small = load_settings({"MAX_DECOMPRESSED_BYTES": str(1024 * 1024)})
    assert refused(bomb, small).code == "archive_too_large"


def test_unsafe_xml_and_external_references_are_refused():
    entity = '<!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
    assert refused(docx(para("&x;"), entity)).code == "unsafe_xml"
    laughs = '<!DOCTYPE d [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
    assert refused(docx(para("&b;"), laughs)).code == "unsafe_xml"
    deep = docx("<w:p>" * 40 + "</w:p>" * 40)
    assert refused(deep).code == "xml_too_complex"


def test_external_hyperlink_is_ignored():
    rels = (
        '<Relationships><Relationship Id="r1" TargetMode="External" '
        'Target="http://127.0.0.1:9/x"/></Relationships>'
    )
    data = zipped(
        {
            "word/document.xml": f"<w:document {NS_W}><w:body>{para('see link')}</w:body></w:document>",
            "word/_rels/document.xml.rels": rels,
        }
    )
    assert parse_file(data, SETTINGS)[0].content == "see link"


def test_caps_apply_to_text_and_word():
    assert (
        refused(b"x" * 100, load_settings({"MAX_EXTRACTED_CHARS": "50"})).code
        == "too_much_text"
    )
    assert (
        refused(b"x" * 3000, load_settings({"MAX_DOCUMENT_CHUNKS": "1"})).code
        == "too_many_chunks"
    )


def test_text_is_cleaned():
    assert parse_file("a\x00b".encode("utf-16"), SETTINGS)[0].content == "ab"
