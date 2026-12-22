"""Strict parsers for the curated sample files. The kind is known, never sniffed."""

import io
import json
import resource
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass

from app.constants import (
    ENVIRONMENTS,
    INVENTORY_HEADERS,
    INVENTORY_SHEET,
    KEY_PATTERNS,
    TEXT_LIMITS,
)
from app.parsers import (
    Cells,
    Fragment,
    Package,
    ParseError,
    limits_from,
    read_sheet,
    run_child,
)
from app.security import clean_text
from app.settings import Settings


@dataclass(frozen=True)
class Curated:
    """Validated records and one source fragment per record, in file order."""

    records: list[dict]
    fragments: list[Fragment]


def invalid(locator: str, field: str) -> ParseError:
    return ParseError("invalid_record", f"{locator}: {field} is invalid")


def normalize_key(value, field: str, locator: str) -> str:
    """Trim and uppercase a hostname or finding code, then check its pattern."""
    key = clean_text(value).strip().upper() if isinstance(value, str) else ""
    if not KEY_PATTERNS[field].fullmatch(key):
        raise invalid(locator, field)
    return key


def clean_field(value, field: str, locator: str, allowed=None) -> str:
    """Trimmed, non-blank string within its length cap or enum."""
    text = clean_text(value).strip() if isinstance(value, str) else ""
    if not text or (allowed and text not in allowed):
        raise invalid(locator, field)
    if len(text) > TEXT_LIMITS.get(field, 500):
        raise invalid(locator, field)
    return text


def unique(records: list[dict], key: str, locators: list[str]) -> None:
    seen = set()
    for record, locator in zip(records, locators):
        if record[key] in seen:
            raise ParseError("duplicate_record", f"{locator}: duplicate {key}")
        seen.add(record[key])


def parse_inventory(data: bytes, limits: dict[str, int]) -> Curated:
    """`Assets` sheet with exact headers. Formulas, macros and links are refused."""
    from openpyxl import load_workbook

    package = Package(data, limits)
    names = package.names()
    for name in names:
        package.read(name)
    if any(n.endswith("vbaProject.bin") or "externalLinks/" in n for n in names):
        raise ParseError("unsafe_workbook", "Macros and external links are not allowed")
    try:
        workbook = load_workbook(
            io.BytesIO(data), read_only=True, data_only=False, keep_links=False
        )
    except Exception:
        raise ParseError("invalid_file", "File could not be read") from None
    try:
        if INVENTORY_SHEET not in workbook.sheetnames:
            raise ParseError("invalid_schema", f"Sheet {INVENTORY_SHEET} is missing")
        sheet = workbook[INVENTORY_SHEET]
        sheet.reset_dimensions()
        rows = read_sheet(sheet.iter_rows(values_only=True), limits, Cells())
    finally:
        workbook.close()
    if not rows or tuple(rows[0]) != INVENTORY_HEADERS:
        raise ParseError(
            "invalid_schema", f"Header must be {', '.join(INVENTORY_HEADERS)}"
        )
    records, fragments, locators = [], [], []
    for number, row in enumerate(rows[1:], 2):
        if not row:
            continue
        locator = f"{INVENTORY_SHEET}!row:{number}"
        if len(row) != len(INVENTORY_HEADERS) or any(
            isinstance(v, str) and v.startswith("=") for v in row
        ):
            raise invalid(locator, "row")
        host, environment, owner, os = row
        record = {
            "hostname": normalize_key(host, "hostname", locator),
            "environment": clean_field(
                environment, "environment", locator, ENVIRONMENTS
            ),
            "owner": clean_field(owner, "owner", locator),
            "os": clean_field(os, "os", locator),
        }
        records.append(record)
        locators.append(locator)
        fragments.append(
            Fragment("inventory_row", locator, " | ".join(record.values()))
        )
    unique(records, "hostname", locators)
    if not records:
        raise ParseError("empty", "File has no records")
    return Curated(records, fragments)


PARSERS: dict[str, Callable[[bytes, dict[str, int]], Curated]] = {
    "inventory_xlsx": parse_inventory,
}


def parse_curated(kind: str, data: bytes, settings: Settings) -> Curated:
    """Parse a known curated kind in a bounded child. Raises `ParseError`."""
    argument = {"kind": kind, "limits": limits_from(settings)}
    payload = run_child("app.curated._main", argument, data, settings)
    return Curated(payload["records"], [Fragment(**f) for f in payload["fragments"]])


def _main(argument: dict) -> None:
    limits = argument["limits"]
    resource.setrlimit(resource.RLIMIT_AS, (limits["parser_memory_bytes"],) * 2)
    try:
        result = PARSERS[argument["kind"]](sys.stdin.buffer.read(), limits)
        out = {
            "records": result.records,
            "fragments": [asdict(f) for f in result.fragments],
        }
    except ParseError as error:
        out = {"error": error.code, "message": error.message}
    except MemoryError:
        out = {"error": "too_large", "message": "File needs more memory than allowed"}
    except Exception:
        out = {"error": "invalid_file", "message": "File could not be read"}
    sys.stdout.write(json.dumps(out))
