"""Visitor file parsers. Run in a bounded child and return fragments, never rows."""

import csv
import datetime
import io
import json
import math
import re
import resource
import sys
import zipfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from app.security import clean_text
from app.settings import Settings
from app.workflow import SubprocessTimeout, run_bounded


class ParseError(Exception):
    """Safe, user-presentable failure. `code` is stable, `message` is shown."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


@dataclass(frozen=True)
class Fragment:
    kind: str
    locator: str
    content: str


def limits_from(settings: Settings) -> dict[str, int]:
    return {
        name: getattr(settings, name)
        for name in (
            "max_pdf_pages",
            "max_extracted_chars",
            "max_document_chunks",
            "chunk_chars",
            "chunk_overlap_chars",
            "parser_memory_bytes",
            "max_decompressed_bytes",
            "max_archive_entries",
            "max_xml_depth",
            "max_xml_nodes",
            "max_spreadsheet_rows",
            "max_spreadsheet_columns",
            "max_spreadsheet_cells",
        )
    }


def chunk_spans(text: str, limits: dict[str, int]) -> Iterator[tuple[int, int]]:
    """Overlapping `(start, end)` windows. Callers never chunk across sections."""
    size, step = (
        limits["chunk_chars"],
        limits["chunk_chars"] - limits["chunk_overlap_chars"],
    )
    start = 0
    while True:
        yield start, min(start + size, len(text))
        if start + size >= len(text):
            return
        start += step


class Budget:
    """Shared character and chunk caps. Exceeding either rejects the whole file."""

    def __init__(self, limits: dict[str, int]) -> None:
        self.limits, self.chars, self.chunks = limits, 0, 0

    def add_text(self, text: str) -> None:
        self.chars += len(text)
        if self.chars > self.limits["max_extracted_chars"]:
            raise ParseError("too_much_text", "File has more text than allowed")

    def add_chunk(self) -> None:
        self.chunks += 1
        if self.chunks > self.limits["max_document_chunks"]:
            raise ParseError("too_many_chunks", "File has more sections than allowed")


def section_fragments(
    kind: str,
    label: str,
    text: str,
    limits: dict[str, int],
    budget: Budget,
) -> list[Fragment]:
    """Chunk one page, section or slide into `label#chunk:N` fragments."""
    budget.add_text(text)
    out = []
    for index, (start, end) in enumerate(chunk_spans(text, limits), 1):
        budget.add_chunk()
        out.append(Fragment(kind, f"{label}#chunk:{index}", text[start:end]))
    return out


def parse_pdf(data: bytes, limits: dict[str, int]) -> list[Fragment]:
    import pdfplumber

    budget, fragments = Budget(limits), []
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > limits["max_pdf_pages"]:
                raise ParseError("too_many_pages", "PDF has more pages than allowed")
            for number, page in enumerate(pdf.pages, 1):
                text = clean_text(page.extract_text() or "").strip()
                if text:
                    fragments += section_fragments(
                        "pdf", f"page:{number}", text, limits, budget
                    )
    except ParseError:
        raise
    except Exception as error:
        if "PDFPasswordIncorrect" in repr(error):
            raise ParseError("encrypted", "Encrypted PDFs are not supported") from None
        raise ParseError("invalid_file", "PDF could not be read") from None
    if not fragments:
        raise ParseError(
            "no_text_layer", "PDF has no text layer and OCR is not supported"
        )
    return fragments


SIGNATURES = (
    (b"\x89PNG", "image"),
    (b"\xff\xd8\xff", "image"),
    (b"GIF8", "image"),
    (b"II*\x00", "image"),
    (b"MM\x00*", "image"),
    (b"\x1f\x8b", "archive"),
    (b"7z\xbc\xaf", "archive"),
    (b"Rar!", "archive"),
    (b"BZh", "archive"),
    (b"\xfd7zXZ", "archive"),
    (b"\x7fELF", "program"),
    (b"MZ", "program"),
    (b"\xca\xfe\xba\xbe", "program"),
    (b"\xfe\xed\xfa", "program"),
    (b"\xcf\xfa\xed\xfe", "program"),
    (b"\xce\xfa\xed\xfe", "program"),
)
REFUSALS = {
    "image": "Images are not supported because there is no OCR",
    "archive": "Archives are not supported. Upload the files inside separately",
    "program": "Programs and binaries are not supported",
}
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
OOXML_PARTS = {
    "word/document.xml": "docx",
    "ppt/presentation.xml": "pptx",
    "xl/workbook.xml": "xlsx",
}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def refuse(kind: str) -> ParseError:
    return ParseError(f"unsupported_{kind}", REFUSALS[kind])


def sniff(data: bytes) -> str:
    """Parser name from the bytes alone: pdf, docx, pptx or text. Never the file name."""
    if data.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"%PDF-"):
        return "pdf"
    for magic, kind in SIGNATURES:
        if data.startswith(magic):
            raise refuse(kind)
    if data.startswith(OLE_MAGIC):
        if "EncryptedPackage".encode("utf-16le") in data:
            raise ParseError("encrypted", "Password-protected files are not supported")
        raise ParseError(
            "unsupported_legacy_office",
            "Old .doc, .xls and .ppt files are not supported. Save as .docx, .pptx or .xlsx",
        )
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if any(info.flag_bits & 1 for info in archive.infolist()):
                    raise ParseError(
                        "encrypted", "Password-protected files are not supported"
                    )
                names = set(archive.namelist())
        except zipfile.BadZipFile:
            raise ParseError("invalid_file", "File could not be read") from None
        for part, parser in OOXML_PARTS.items():
            if part in names:
                return parser
        raise refuse("archive")
    return "text"


class Package:
    """Zip reader that counts bytes actually decompressed, not declared sizes."""

    def __init__(self, data: bytes, limits: dict[str, int]) -> None:
        self.archive = zipfile.ZipFile(io.BytesIO(data))
        infos = self.archive.infolist()
        self.remaining = limits["max_decompressed_bytes"]
        if (
            len(infos) > limits["max_archive_entries"]
            or sum(info.file_size for info in infos) > self.remaining
        ):
            raise ParseError(
                "archive_too_large", "File expands beyond the allowed size"
            )

    def names(self) -> list[str]:
        return self.archive.namelist()

    def read(self, name: str) -> bytes:
        with self.archive.open(name) as member:
            raw = member.read(self.remaining + 1)
        if len(raw) > self.remaining:
            raise ParseError(
                "archive_too_large", "File expands beyond the allowed size"
            )
        self.remaining -= len(raw)
        return raw


def read_xml(package: Package, name: str, limits: dict[str, int]):
    return parse_xml(package.read(name), limits)


def parse_xml(raw: bytes, limits: dict[str, int]):
    """Parse without DTDs or entities, bounded by depth and node count."""
    root, depth, nodes = None, 0, 0
    try:
        for event, element in ElementTree.iterparse(
            io.BytesIO(raw),
            events=("start", "end"),
            forbid_dtd=True,
        ):
            if event == "end":
                depth -= 1
                continue
            depth, nodes = depth + 1, nodes + 1
            if depth > limits["max_xml_depth"] or nodes > limits["max_xml_nodes"]:
                raise ParseError("xml_too_complex", "File structure is too complex")
            root = element if root is None else root
    except DefusedXmlException:
        raise ParseError("unsafe_xml", "File uses unsafe XML features") from None
    except ElementTree.ParseError:
        raise ParseError("invalid_file", "File could not be read") from None
    return root


def text_of(element, tag: str) -> str:
    return "".join(node.text or "" for node in element.iter(tag))


def parse_docx(data: bytes, limits: dict[str, int]) -> list[Fragment]:
    """Headings, paragraphs and tables in order. Each heading starts a section."""
    body = read_xml(Package(data, limits), "word/document.xml", limits).find(f"{W}body")
    sections: list[list[str]] = [[]]
    for node in body if body is not None else ():
        if node.tag == f"{W}p":
            style = node.find(f"{W}pPr/{W}pStyle")
            heading = style is not None and style.get(f"{W}val", "").lower().startswith(
                ("heading", "title")
            )
            if heading and sections[-1]:
                sections.append([])
            sections[-1].append(text_of(node, f"{W}t"))
        elif node.tag == f"{W}tbl":
            for row in node.iter(f"{W}tr"):
                cells = (
                    " ".join(text_of(c, f"{W}t") for c in cell.iter(f"{W}p"))
                    for cell in row.findall(f"{W}tc")
                )
                sections[-1].append(" | ".join(cells))
    budget, fragments, number = Budget(limits), [], 0
    for lines in sections:
        text = clean_text("\n".join(line for line in lines if line.strip())).strip()
        if text:
            number += 1
            fragments += section_fragments(
                "word", f"section:{number}", text, limits, budget
            )
    return fragments


def parse_pptx(data: bytes, limits: dict[str, int]) -> list[Fragment]:
    package, budget, fragments = Package(data, limits), Budget(limits), []
    slides = sorted(
        (int(m[1]), name)
        for name in package.names()
        if (m := re.fullmatch(r"ppt/slides/slide(\d+)\.xml", name))
    )
    for number, name in slides:
        root = read_xml(package, name, limits)
        lines = (text_of(p, f"{A}t") for p in root.iter(f"{A}p"))
        text = clean_text("\n".join(line for line in lines if line.strip())).strip()
        if text:
            fragments += section_fragments(
                "text", f"slide:{number}", text, limits, budget
            )
    return fragments


def decode_text(data: bytes) -> str:
    """UTF-8, or UTF-16 with a byte-order mark. Anything else is binary."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif b"\x00" in data:
        raise ParseError("unsupported_binary", "File is binary, not text")
    else:
        encoding = "utf-8-sig"
    try:
        return data.decode(encoding)
    except UnicodeDecodeError:
        raise ParseError(
            "unsupported_encoding",
            "Text must be UTF-8 or UTF-16 with a byte-order mark",
        ) from None


def parse_text(data: bytes, limits: dict[str, int]) -> list[Fragment]:
    """Plain text by line range, or CSV when every sampled line splits the same way."""
    raw = clean_text(decode_text(data)).strip("\r\n")
    text = raw.strip()
    if not text:
        raise ParseError("empty", "File has no text")
    if delimiter := csv_delimiter(raw):
        rows = csv_rows(raw, delimiter)
        return spreadsheet_fragments(
            [("csv", read_sheet(rows, limits, Cells()))], limits
        )
    budget, fragments, seen = Budget(limits), [], set()
    budget.add_text(text)
    for index, (start, end) in enumerate(chunk_spans(text, limits), 1):
        budget.add_chunk()
        first = text.count("\n", 0, start) + 1
        last = text.count("\n", 0, max(end - 1, start)) + 1
        locator = f"lines:{first}-{last}"
        if locator in seen:
            locator += f"#chunk:{index}"
        seen.add(locator)
        fragments.append(Fragment("text", locator, text[start:end]))
    return fragments


NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?")
SAMPLE_LINES = 20
ROWS_PER_CHUNK = 20
TOP_VALUES = 3


class Cells:
    """Running cell count across sheets for the workbook-wide cap."""

    count = 0


def csv_delimiter(text: str) -> str | None:
    """Delimiter when the first lines all split into the same 2+ columns."""
    lines = [line for line in text.splitlines()[:SAMPLE_LINES] if line.strip()]
    if len(lines) < 2:
        return None
    try:
        dialect = csv.Sniffer().sniff("\n".join(lines), delimiters=",;\t|")
        widths = {len(row) for row in csv.reader(lines, dialect)}
    except csv.Error:
        return None
    return dialect.delimiter if len(widths) == 1 and min(widths) >= 2 else None


def csv_value(cell: str):
    cell = cell.strip()
    if NUMBER.fullmatch(cell):
        return float(cell) if re.search(r"[.eE]", cell) else int(cell)
    return cell or None


def csv_rows(text: str, delimiter: str) -> Iterator[list]:
    try:
        for row in csv.reader(io.StringIO(text), delimiter=delimiter):
            yield [csv_value(cell) for cell in row]
    except csv.Error:
        raise ParseError("invalid_file", "CSV could not be read") from None


def read_sheet(
    rows: Iterable[Iterable], limits: dict[str, int], cells: Cells
) -> list[list]:
    """Collect rows, refusing the whole file past a row, column or cell cap."""
    out = []
    for row in rows:
        row = list(row)
        while row and row[-1] is None:
            row.pop()
        cells.count += len(row)
        if (
            len(out) >= limits["max_spreadsheet_rows"]
            or len(row) > limits["max_spreadsheet_columns"]
            or cells.count > limits["max_spreadsheet_cells"]
        ):
            raise ParseError(
                "spreadsheet_too_large", "Spreadsheet is larger than allowed"
            )
        out.append(row)
    return out


def cell_text(value, limit: int) -> str:
    text = "" if value is None else clean_text(str(value)).replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 3] + "..."


def number_text(value: float) -> str:
    return f"{value:.10g}"


def value_kind(value) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return "date" if isinstance(value, (datetime.date, datetime.time)) else "text"


def profile_lines(
    name: str, header: list[str], rows: list[list], width: int
) -> list[str]:
    """Per column facts computed in code, never by a model."""
    lines = [f"Sheet {name}: {len(rows)} rows, {width} columns"]
    for index in range(width):
        values = [row[index] if index < len(row) else None for row in rows]
        values = [v for v in values if v is not None and str(v).strip() != ""]
        kinds = Counter(value_kind(v) for v in values)
        kind = next(iter(kinds)) if len(kinds) == 1 else "mixed" if kinds else "empty"
        detail = (
            ", ".join(f"{k} {n}" for k, n in kinds.items()) if kind == "mixed" else ""
        )
        line = (
            f"{name} | {cell_text(header[index], 60)}: {kind}"
            f"{f' ({detail})' if detail else ''}, {len(values)} values, "
            f"{len(rows) - len(values)} missing"
        )
        numbers = [v for v in values if value_kind(v) == "number" and math.isfinite(v)]
        if numbers:
            line += (
                f", min {number_text(min(numbers))}, max {number_text(max(numbers))}"
                f", sum {number_text(math.fsum(numbers))}"
                f", average {number_text(math.fsum(numbers) / len(numbers))}"
            )
        words = Counter(v.strip() for v in values if value_kind(v) == "text")
        if words:
            top = ", ".join(
                f'"{cell_text(word, 40)}" ({n})'
                for word, n in words.most_common(TOP_VALUES)
            )
            line += f", most common {top}"
        lines.append(line)
    return lines


def spreadsheet_fragments(
    sheets: list[tuple[str, list[list]]], limits: dict[str, int]
) -> list[Fragment]:
    """Profile fragments first, then about 20 rows per chunk with the header repeated."""
    budget, profile, chunks = Budget(limits), [], []
    clip = limits["chunk_chars"] // 2
    for name, rows in sheets:
        width = max(map(len, rows), default=0)
        first = rows[0] if rows else []
        has_header = bool(first) and all(
            isinstance(v, str) for v in first if v is not None
        )
        header = [
            cell_text(first[i] if has_header and i < len(first) else None, clip)
            or f"column {i + 1}"
            for i in range(width)
        ]
        start = 1 if has_header else 0
        body = [row for row in rows[start:] if any(v is not None for v in row)]
        profile += profile_lines(name, header, body, width)
        head = " | ".join(header)
        pending: list[tuple[int, str]] = []
        size = len(head)

        def flush():
            nonlocal size
            if pending:
                chunks.append(
                    Fragment(
                        "spreadsheet",
                        f"{name}!rows:{pending[0][0]}-{pending[-1][0]}",
                        "\n".join([head, *(line for _, line in pending)]),
                    )
                )
            pending.clear()
            size = len(head)

        for number, row in enumerate(rows[start:], start + 1):
            if not any(v is not None for v in row):
                continue
            line = " | ".join(cell_text(v, clip) for v in row)
            if (
                len(pending) >= ROWS_PER_CHUNK
                or size + len(line) + 1 > limits["chunk_chars"]
            ):
                flush()
            pending.append((number, line))
            size += len(line) + 1
        flush()
    fragments, piece = [], []
    for line in [*profile, None]:
        if piece and (
            line is None
            or sum(map(len, piece)) + len(line) + len(piece) > limits["chunk_chars"]
        ):
            fragments.append(
                Fragment(
                    "spreadsheet",
                    f"profile#chunk:{len(fragments) + 1}",
                    "\n".join(piece),
                )
            )
            piece = []
        if line is not None:
            piece.append(line)
    for fragment in [*fragments, *chunks]:
        budget.add_text(fragment.content)
        budget.add_chunk()
    return [*fragments, *chunks]


def parse_xlsx(data: bytes, limits: dict[str, int]) -> list[Fragment]:
    """Stored values of every sheet. Formulas, macros and links are never run."""
    from openpyxl import load_workbook

    Package(data, limits)
    workbook = load_workbook(
        io.BytesIO(data), read_only=True, data_only=True, keep_links=False
    )
    try:
        cells, sheets = Cells(), []
        for sheet in workbook.worksheets:
            sheet.reset_dimensions()
            sheets.append(
                (
                    clean_text(sheet.title),
                    read_sheet(sheet.iter_rows(values_only=True), limits, cells),
                )
            )
    finally:
        workbook.close()
    return spreadsheet_fragments(sheets, limits)


PARSERS: dict[str, Callable[[bytes, dict[str, int]], list[Fragment]]] = {
    "pdf": parse_pdf,
    "docx": parse_docx,
    "pptx": parse_pptx,
    "xlsx": parse_xlsx,
    "text": parse_text,
}


def run_child(entry: str, argument, data: bytes, settings: Settings) -> dict:
    """Run `module.function(argument)` in a killable child and return its JSON payload."""
    module, function = entry.rsplit(".", 1)
    try:
        result = run_bounded(
            [
                sys.executable,
                "-c",
                f"import sys;sys.path.insert(0,{str(Path(__file__).parents[1])!r});"
                f"from {module} import {function} as f;f(__import__('json').loads(sys.argv[1]))",
                json.dumps(argument),
            ],
            settings.parser_timeout_seconds,
            data,
        )
    except SubprocessTimeout:
        raise ParseError("parse_timeout", "File took too long to read") from None
    try:
        payload = json.loads(result.stdout)
    except ValueError:
        raise ParseError("invalid_file", "File could not be read") from None
    if "error" in payload:
        raise ParseError(payload["error"], payload["message"])
    return payload


def parse_file(data: bytes, settings: Settings) -> list[Fragment]:
    """Parse in a killable child with a memory cap. Raises `ParseError`."""
    payload = run_child("app.parsers._main", limits_from(settings), data, settings)
    return [Fragment(**item) for item in payload["fragments"]]


def _main(limits: dict[str, int]) -> None:
    resource.setrlimit(resource.RLIMIT_AS, (limits["parser_memory_bytes"],) * 2)
    try:
        data = sys.stdin.buffer.read()
        fragments = PARSERS[sniff(data)](data, limits)
        out = {"fragments": [asdict(f) for f in fragments]}
    except ParseError as error:
        out = {"error": error.code, "message": error.message}
    except MemoryError:
        out = {"error": "too_large", "message": "File needs more memory than allowed"}
    except Exception:
        out = {"error": "invalid_file", "message": "File could not be read"}
    sys.stdout.write(json.dumps(out))
