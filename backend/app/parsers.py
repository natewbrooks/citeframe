"""Visitor file parsers. Run in a bounded child and return fragments, never rows."""

import io
import json
import resource
import sys
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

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


def parse_pdf(data: bytes, limits: dict[str, int]) -> list[Fragment]:
    import pdfplumber

    budget, fragments = Budget(limits), []
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > limits["max_pdf_pages"]:
                raise ParseError("too_many_pages", "PDF has more pages than allowed")
            for number, page in enumerate(pdf.pages, 1):
                text = clean_text(page.extract_text() or "").strip()
                budget.add_text(text)
                if not text:
                    continue
                for index, (start, end) in enumerate(chunk_spans(text, limits), 1):
                    budget.add_chunk()
                    fragments.append(
                        Fragment("pdf", f"page:{number}#chunk:{index}", text[start:end])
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


PARSERS: dict[str, Callable[[bytes, dict[str, int]], list[Fragment]]] = {
    "pdf": parse_pdf,
}


def parse_file(kind: str, data: bytes, settings: Settings) -> list[Fragment]:
    """Parse in a killable child with a memory cap. Raises `ParseError`."""
    try:
        result = run_bounded(
            [
                sys.executable,
                "-c",
                f"import sys;sys.path.insert(0,{str(Path(__file__).parents[1])!r});"
                "from app.parsers import _main;_main(sys.argv[1],__import__('json').loads(sys.argv[2]))",
                kind,
                json.dumps(limits_from(settings)),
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
    return [Fragment(**item) for item in payload["fragments"]]


def _main(kind: str, limits: dict[str, int]) -> None:
    resource.setrlimit(resource.RLIMIT_AS, (limits["parser_memory_bytes"],) * 2)
    try:
        fragments = PARSERS[kind](sys.stdin.buffer.read(), limits)
        out = {"fragments": [asdict(f) for f in fragments]}
    except ParseError as error:
        out = {"error": error.code, "message": error.message}
    except MemoryError:
        out = {"error": "too_large", "message": "File needs more memory than allowed"}
    sys.stdout.write(json.dumps(out))
