"""Strict parsers for the curated sample files. The kind is known, never sniffed."""

import datetime
import io
import json
import re
import resource
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass

import yaml

from app.constants import (
    DISCOVERY_DATES,
    ENVIRONMENTS,
    FINDING_FIELDS,
    INVENTORY_HEADERS,
    INVENTORY_SHEET,
    KEY_PATTERNS,
    NETWORK_ATTRIBUTES,
    REMEDIATION_DAYS,
    SEVERITIES,
    STATUSES,
    TEXT_LIMITS,
)
from app.parsers import (
    Cells,
    Fragment,
    Package,
    ParseError,
    limits_from,
    parse_xml,
    read_sheet,
    run_child,
)
from app.security import clean_text, contains_unsafe_text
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


def unique(records: list[dict], keys: tuple[str, ...], locators: list[str]) -> None:
    seen = set()
    for record, locator in zip(records, locators):
        value = tuple(record[key] for key in keys)
        if value in seen:
            raise ParseError(
                "duplicate_record", f"{locator}: duplicate {'/'.join(keys)}"
            )
        seen.add(value)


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
    unique(records, ("hostname",), locators)
    if not records:
        raise ParseError("empty", "File has no records")
    return Curated(records, fragments)


def parse_network(data: bytes, limits: dict[str, int]) -> Curated:
    """`<network>` of `<asset hostname segment externally_accessible/>` elements."""
    if len(data) > limits["max_decompressed_bytes"]:
        raise ParseError("too_large", "File is larger than allowed")
    root = parse_xml(data, limits)
    if root.tag != "network" or root.attrib or (root.text or "").strip():
        raise ParseError("invalid_schema", "Root element must be network")
    records, fragments, locators = [], [], []
    for number, node in enumerate(root, 1):
        locator = f"/network/asset[{number}]"
        if (
            node.tag != "asset"
            or len(node)
            or (node.text or "").strip()
            or set(node.attrib) != set(NETWORK_ATTRIBUTES)
        ):
            raise invalid(locator, "element")
        flag = node.get("externally_accessible").strip()
        if flag not in ("true", "false"):
            raise invalid(locator, "externally_accessible")
        record = {
            "hostname": normalize_key(node.get("hostname"), "hostname", locator),
            "segment": clean_field(node.get("segment"), "segment", locator),
            "externally_accessible": flag == "true",
        }
        records.append(record)
        locators.append(locator)
        content = f"{record['hostname']} | {record['segment']} | {flag}"
        fragments.append(Fragment("network_row", locator, content))
    unique(records, ("hostname",), locators)
    if not records:
        raise ParseError("empty", "File has no records")
    return Curated(records, fragments)


def reject_duplicates(pairs: list[tuple[str, object]]) -> dict:
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ParseError("duplicate_key", "JSON object has a duplicate name")
    return dict(pairs)


def reject_constant(name: str):
    raise ParseError("invalid_file", "JSON numbers must be finite")


def parse_findings(data: bytes, limits: dict[str, int]) -> Curated:
    """Array of finding objects with exact keys, ISO dates and known enums."""
    if len(data) > limits["max_decompressed_bytes"]:
        raise ParseError("too_large", "File is larger than allowed")
    try:
        items = json.loads(
            data.decode("utf-8-sig"),
            object_pairs_hook=reject_duplicates,
            parse_constant=reject_constant,
        )
    except (ValueError, RecursionError):
        raise ParseError("invalid_file", "File could not be read") from None
    if not isinstance(items, list):
        raise ParseError("invalid_schema", "File must be an array of findings")
    if not items:
        raise ParseError("empty", "File has no records")
    if len(items) > limits["max_spreadsheet_rows"]:
        raise ParseError("too_many_records", "File has more records than allowed")
    if contains_unsafe_text(items):
        raise ParseError("invalid_file", "Text contains unsupported characters")
    records, fragments, locators = [], [], []
    for index, item in enumerate(items):
        locator = f"/{index}"
        if not isinstance(item, dict) or set(item) != set(FINDING_FIELDS):
            raise invalid(locator, "object")
        day = item["discovered_on"]
        if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            raise invalid(locator, "discovered_on")
        try:
            discovered = datetime.date.fromisoformat(day)
        except ValueError:
            raise invalid(locator, "discovered_on") from None
        if not DISCOVERY_DATES[0] <= discovered <= DISCOVERY_DATES[1]:
            raise invalid(locator, "discovered_on")
        record = {
            "finding_code": normalize_key(
                item["finding_code"], "finding_code", locator
            ),
            "hostname": normalize_key(item["hostname"], "hostname", locator),
            "title": clean_field(item["title"], "title", locator),
            "severity": clean_field(item["severity"], "severity", locator, SEVERITIES),
            "discovered_on": day,
            "status": clean_field(item["status"], "status", locator, STATUSES),
        }
        records.append(record)
        locators.append(locator)
        fragments.append(Fragment("finding_row", locator, " | ".join(record.values())))
    unique(records, ("hostname", "finding_code"), locators)
    return Curated(records, fragments)


class StrictLoader(yaml.SafeLoader):
    """Plain mappings and scalars only: no anchors, aliases, tags, merges or repeats."""

    limits: dict[str, int]
    nodes = depth = 0

    def compose_node(self, parent, index):
        event = self.peek_event()
        if isinstance(event, yaml.AliasEvent) or event.anchor or event.tag:
            raise ParseError("unsafe_yaml", "Anchors, aliases and tags are not allowed")
        self.nodes, self.depth = self.nodes + 1, self.depth + 1
        if (
            self.nodes > self.limits["max_xml_nodes"]
            or self.depth > self.limits["max_xml_depth"]
        ):
            raise ParseError("yaml_too_complex", "File structure is too complex")
        try:
            return super().compose_node(parent, index)
        finally:
            self.depth -= 1

    def construct_mapping(self, node, deep=False):
        keys = [key.value for key, _ in node.value]
        if any(key.tag != "tag:yaml.org,2002:str" for key, _ in node.value):
            raise ParseError("invalid_schema", "Mapping keys must be plain strings")
        if len(keys) != len(set(keys)):
            raise ParseError("duplicate_key", "YAML mapping has a duplicate key")
        return super().construct_mapping(node, deep)


def parse_policy(data: bytes, limits: dict[str, int]) -> Curated:
    """`rules` mapping of severity to a whole number of remediation days."""
    if len(data) > limits["max_decompressed_bytes"]:
        raise ParseError("too_large", "File is larger than allowed")
    try:
        loader = StrictLoader(data.decode("utf-8-sig"))
        loader.limits = limits
        try:
            document = loader.get_single_data()
        finally:
            loader.dispose()
    except (yaml.YAMLError, UnicodeDecodeError, RecursionError):
        raise ParseError("invalid_file", "File could not be read") from None
    rules = document.get("rules") if isinstance(document, dict) else None
    if not isinstance(rules, dict) or set(document) != {"rules"}:
        raise ParseError("invalid_schema", "File must be a rules mapping")
    if not rules:
        raise ParseError("empty", "File has no records")
    records, fragments = [], []
    for severity, days in rules.items():
        locator = f"rules.{severity}"
        low, high = REMEDIATION_DAYS
        if severity not in SEVERITIES or not (
            type(days) is int and low <= days <= high
        ):
            raise invalid(locator, "rule")
        records.append({"severity": severity, "remediation_days": days})
        fragments.append(Fragment("policy_rule", locator, f"{severity} | {days}"))
    return Curated(records, fragments)


PARSERS: dict[str, Callable[[bytes, dict[str, int]], Curated]] = {
    "inventory_xlsx": parse_inventory,
    "network_xml": parse_network,
    "findings_json": parse_findings,
    "policy_yaml": parse_policy,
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
