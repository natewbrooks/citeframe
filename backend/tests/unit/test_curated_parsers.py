"""Strict curated sample parsers."""

import io
import json
import zipfile
from pathlib import Path

import pytest
from app.curated import (
    normalize_key,
    parse_curated,
    parse_findings,
    parse_inventory,
    parse_network,
    parse_policy,
)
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


def network(*assets, root="network"):
    return f"<{root}>{''.join(assets)}</{root}>".encode()


def asset(host="web-01", segment="dmz", flag="true", extra=""):
    return (
        f'<asset hostname="{host}" segment="{segment}" '
        f'externally_accessible="{flag}"{extra}/>'
    )


def network_code(data, limits=LIMITS):
    with pytest.raises(ParseError) as error:
        parse_network(data, limits)
    return error.value


def test_network_fixture_parses_with_locators():
    result = parse_curated(
        "network_xml", (FIXTURES / "network.xml").read_bytes(), SETTINGS
    )
    assert [r["hostname"] for r in result.records] == [
        "WEB-01",
        "DB-01",
        "API-01",
        "DEV-01",
    ]
    assert [r["externally_accessible"] for r in result.records] == [
        True,
        False,
        True,
        False,
    ]
    assert result.fragments[1].locator == "/network/asset[2]"
    assert result.fragments[1].content == "DB-01 | internal | false"


def test_network_invalid_boolean_fixture_is_rejected():
    data = (FIXTURES / "invalid/invalid-boolean.xml").read_bytes()
    error = network_code(data)
    assert error.message == "/network/asset[1]: externally_accessible is invalid"


@pytest.mark.parametrize("flag", ["True", "1", "yes", "", "TRUE"])
def test_network_booleans_are_strict(flag):
    assert network_code(network(asset(flag=flag))).code == "invalid_record"


def test_network_duplicate_host_and_shape_errors():
    assert network_code(network(asset(), asset("WEB-01"))).code == "duplicate_record"
    assert network_code(network(root="other")).code == "invalid_schema"
    assert network_code(network()).code == "empty"
    for bad in (asset(extra=' x="1"'), "<asset/>", "<host/>", asset("bad host")):
        assert network_code(network(bad)).code == "invalid_record"


def test_network_unsafe_and_malformed_xml():
    entity = b'<!DOCTYPE n [<!ENTITY e "x">]><network/>'
    external = b'<!DOCTYPE n SYSTEM "http://example.com/x.dtd"><network/>'
    assert network_code(entity).code == "unsafe_xml"
    assert network_code(external).code == "unsafe_xml"
    assert network_code(b"<network><asset></network>").code == "invalid_file"


def test_network_depth_node_and_byte_caps():
    deep = b"<network>" + b"<a>" * 5 + b"</a>" * 5 + b"</network>"
    assert network_code(deep, {**LIMITS, "max_xml_depth": 4}).code == "xml_too_complex"
    two = network(asset(), asset("db-01"))
    assert network_code(two, {**LIMITS, "max_xml_nodes": 2}).code == "xml_too_complex"
    assert (
        network_code(two, {**LIMITS, "max_decompressed_bytes": 10}).code == "too_large"
    )


def finding(**changes):
    item = {
        "finding_code": " f-001 ",
        "hostname": "web-01",
        "title": " Patch ",
        "severity": "critical",
        "discovered_on": "2026-12-05",
        "status": "open",
    }
    return {**item, **changes}


def findings_error(data, limits=LIMITS):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    with pytest.raises(ParseError) as error:
        parse_findings(raw, limits)
    return error.value


def test_findings_fixture_parses_with_pointer_locators():
    result = parse_curated(
        "findings_json", (FIXTURES / "findings.json").read_bytes(), SETTINGS
    )
    assert [r["finding_code"] for r in result.records] == [
        f"F-00{n}" for n in range(1, 6)
    ]
    assert [f.locator for f in result.fragments][:4] == ["/0", "/1", "/2", "/3"]
    assert result.fragments[3].content == (
        "F-004 | DEV-01 | Development package update | medium | 2026-12-15 | open"
    )


def test_findings_are_normalized():
    record = parse_findings(json.dumps([finding()]).encode(), LIMITS).records[0]
    assert record["finding_code"] == "F-001"
    assert record["hostname"] == "WEB-01"
    assert record["title"] == "Patch"


def test_duplicate_json_names_are_rejected():
    data = (FIXTURES / "invalid/duplicate-key.json").read_bytes()
    assert findings_error(data).code == "duplicate_key"
    nested = b'[{"a":1,"a":2}]'
    assert findings_error(nested).code == "duplicate_key"


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_numbers_are_rejected(constant):
    assert findings_error(f'[{{"x":{constant}}}]'.encode()).code == "invalid_file"


@pytest.mark.parametrize(
    "changes",
    [
        {"severity": "Critical"},
        {"severity": "urgent"},
        {"status": "closed"},
        {"discovered_on": "2026-13-01"},
        {"discovered_on": "20261205"},
        {"discovered_on": "2026-12-05T00:00:00"},
        {"discovered_on": "1899-12-31"},
        {"discovered_on": "2101-01-01"},
        {"discovered_on": 20261205},
        {"title": "  "},
        {"title": "x" * 501},
        {"finding_code": "F 1"},
        {"finding_code": "F" * 101},
        {"hostname": ""},
        {"hostname": 7},
        {"title": "a\x00b"},
        {"title": "a\ud800b"},
    ],
)
def test_invalid_finding_values_are_rejected(changes):
    error = findings_error([finding(), finding(**changes)])
    assert error.code in ("invalid_record", "invalid_file")
    assert error.code == "invalid_file" or error.message.startswith("/1:")


def test_findings_schema_errors():
    assert findings_error({"a": 1}).code == "invalid_schema"
    assert findings_error([]).code == "empty"
    assert findings_error(b"not json").code == "invalid_file"
    assert findings_error(b"\xff\xfe").code == "invalid_file"
    assert findings_error([1]).code == "invalid_record"
    assert findings_error([{**finding(), "extra": 1}]).code == "invalid_record"
    missing = finding()
    del missing["status"]
    assert findings_error([missing]).code == "invalid_record"


def test_findings_duplicates_and_caps():
    assert findings_error([finding(), finding(finding_code="F-001")]).code == (
        "duplicate_record"
    )
    ok = [finding(), finding(hostname="db-01")]
    assert (
        parse_findings(json.dumps(ok).encode(), LIMITS).records[1]["hostname"]
        == "DB-01"
    )
    assert findings_error(ok, {**LIMITS, "max_spreadsheet_rows": 1}).code == (
        "too_many_records"
    )
    assert findings_error(b"[" * 100000, LIMITS).code == "invalid_file"


def policy_error(text, limits=LIMITS):
    raw = text if isinstance(text, bytes) else text.encode()
    with pytest.raises(ParseError) as error:
        parse_policy(raw, limits)
    return error.value


def test_policy_fixture_parses_with_rule_locators():
    result = parse_curated(
        "policy_yaml", (FIXTURES / "patch-policy.yaml").read_bytes(), SETTINGS
    )
    assert result.records == [
        {"severity": "critical", "remediation_days": 7},
        {"severity": "high", "remediation_days": 14},
        {"severity": "medium", "remediation_days": 30},
        {"severity": "low", "remediation_days": 90},
    ]
    assert result.fragments[0].locator == "rules.critical"
    assert result.fragments[0].content == "critical | 7"


def test_policy_invalid_days_fixture_and_bounds():
    data = (FIXTURES / "invalid/invalid-days.yaml").read_bytes()
    assert policy_error(data).message == "rules.critical: rule is invalid"
    assert parse_policy(b"rules:\n  low: 1\n  high: 3650\n", LIMITS).records
    for bad in ("0", "3651", "-1", "true", "7.0", '"7"', "null", "[7]", "{a: 1}"):
        assert policy_error(f"rules:\n  low: {bad}\n").code in (
            "invalid_record",
            "invalid_schema",
        )


def test_policy_schema_errors():
    assert policy_error("rules:\n  urgent: 3\n").code == "invalid_record"
    assert policy_error("rules:\n  Critical: 3\n").code == "invalid_record"
    assert policy_error("- a\n").code == "invalid_schema"
    assert policy_error("").code == "invalid_schema"
    assert policy_error("rules: {}\n").code == "empty"
    assert policy_error("rules:\n  low: 1\nother: 2\n").code == "invalid_schema"
    assert policy_error("rules:\n  1: 2\n").code == "invalid_schema"
    assert policy_error("rules:\n  <<: {low: 1}\n").code == "invalid_schema"
    assert policy_error("rules:\n  low: 1\n---\nrules:\n  low: 2\n").code == (
        "invalid_file"
    )
    assert policy_error(b"\xff").code == "invalid_file"
    assert policy_error("rules: [").code == "invalid_file"


@pytest.mark.parametrize(
    "text",
    [
        "rules: &a\n  low: 1\nother: *a\n",
        "rules: &a\n  low: 1\n",
        "rules:\n  low: *a\n",
        "rules: !!python/object/apply:os.system [x]\n",
        "rules: !custom\n  low: 1\n",
        "rules: !!map\n  low: 1\n",
        "rules:\n  low: !!int 1\n",
    ],
)
def test_policy_unsafe_yaml_is_rejected(text):
    assert policy_error(text).code == "unsafe_yaml"


def test_policy_duplicate_keys_and_caps():
    assert policy_error("rules:\n  low: 1\n  low: 2\n").code == "duplicate_key"
    assert policy_error("rules:\n  low: 1\nrules:\n  low: 2\n").code == "duplicate_key"
    assert policy_error("rules:\n  low: 1\n", {**LIMITS, "max_xml_depth": 1}).code == (
        "yaml_too_complex"
    )
    assert policy_error("rules:\n  low: 1\n", {**LIMITS, "max_xml_nodes": 2}).code == (
        "yaml_too_complex"
    )
    assert policy_error("rules: {}", {**LIMITS, "max_decompressed_bytes": 3}).code == (
        "too_large"
    )
    deep = "a: " + "[" * 5000
    assert policy_error(deep).code in ("invalid_file", "yaml_too_complex")
