"""Generate synthetic assessment inputs; regeneration is a reviewed version change."""

import argparse
import json
import re
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from openpyxl import Workbook
from reportlab.pdfgen.canvas import Canvas

ASSETS = [
    ("WEB-01", "production", "Infrastructure", "RHEL 9"),
    ("DB-01", "production", "Database", "PostgreSQL on RHEL 9"),
    ("API-01", "production", "Platform", "RHEL 9"),
    ("DEV-01", "development", "Engineering", "Fedora"),
]
FINDINGS = [
    (
        "F-001",
        "WEB-01",
        "Critical web package update",
        "critical",
        "2026-12-05",
        "open",
    ),
    (
        "F-002",
        "DB-01",
        "Critical database package update",
        "critical",
        "2026-12-18",
        "open",
    ),
    (
        "F-003",
        "API-01",
        "High priority API package update",
        "high",
        "2026-12-01",
        "open",
    ),
    ("F-004", "DEV-01", "Development package update", "medium", "2026-12-15", "open"),
    (
        "F-005",
        "WEB-01",
        "Resolved low priority package update",
        "low",
        "2026-11-01",
        "resolved",
    ),
]
FINDING_FIELDS = (
    "finding_code",
    "hostname",
    "title",
    "severity",
    "discovered_on",
    "status",
)


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def write_inventory(path: Path, rows: list[tuple]) -> None:
    workbook = Workbook()
    workbook.properties.created = workbook.properties.modified = datetime(2026, 12, 22)
    sheet = workbook.active
    sheet.title = "Assets"
    sheet.append(("hostname", "environment", "owner", "os"))
    for row in rows:
        sheet.append(row)
    data = BytesIO()
    workbook.save(data)
    workbook.close()
    # ZIP member timestamps otherwise change even when worksheet content is identical.
    with ZipFile(data) as source, ZipFile(path, "w", ZIP_DEFLATED) as target:
        for name in sorted(source.namelist()):
            info = ZipInfo(name, date_time=(2026, 12, 22, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o600 << 16
            content = source.read(name)
            if name == "docProps/core.xml":
                # openpyxl resets modified at save; normalize it alongside ZIP timestamps.
                content = re.sub(
                    rb"(<dcterms:modified[^>]*>)[^<]+",
                    rb"\g<1>2026-12-22T00:00:00Z",
                    content,
                )
            target.writestr(info, content)


def generate_fixtures(output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    invalid = output / "invalid"
    invalid.mkdir(exist_ok=True)
    write_inventory(output / "inventory.xlsx", ASSETS)
    network = (
        "<network>\n"
        + "".join(
            f'  <asset hostname="{host}" segment="{segment}" externally_accessible="{external}"/>\n'
            for host, segment, external in [
                ("WEB-01", "dmz", "true"),
                ("DB-01", "internal", "false"),
                ("API-01", "dmz", "true"),
                ("DEV-01", "dev", "false"),
            ]
        )
        + "</network>\n"
    )
    (output / "network.xml").write_text(network, encoding="utf-8")
    write_json(
        output / "findings.json", [dict(zip(FINDING_FIELDS, row)) for row in FINDINGS]
    )
    (output / "patch-policy.yaml").write_text(
        "rules:\n  critical: 7\n  high: 14\n  medium: 30\n  low: 90\n", encoding="utf-8"
    )
    canvas = Canvas(str(output / "assessment.pdf"), invariant=1, pageCompression=0)
    canvas.setTitle("Citeframe synthetic technical assessment")
    canvas.setAuthor("Citeframe")
    pages = [
        (
            "Synthetic remediation policy",
            [
                "Synthetic portfolio data only. No actual vulnerabilities or compliance claims.",
                "Critical findings: remediate within 7 calendar days of discovery.",
                "High: 14 days. Medium: 30 days. Low: 90 days.",
                "The structured patch-policy.yaml is authoritative for deadline calculations.",
            ],
        ),
        (
            "Technical assessment snapshot",
            [
                "Deadline evaluation date: December 22, 2026. Stored status is a snapshot.",
                "WEB-01: Infrastructure owns the critical finding discovered December 5.",
                "Its deadline is December 12; it is open and 10 days overdue.",
                "API-01: Platform owns the high finding due December 15, 7 days overdue.",
                "Network exposure is recorded explicitly; findings do not prove exploitation.",
            ],
        ),
    ]
    for number, (heading, lines) in enumerate(pages, 1):
        canvas.setFont("Helvetica-Bold", 16)
        canvas.drawString(48, 780, heading)
        canvas.setFont("Helvetica", 10)
        for index, line in enumerate(lines):
            canvas.drawString(48, 744 - index * 24, line)
        canvas.drawString(48, 40, f"Page {number}")
        canvas.showPage()
    canvas.save()
    write_inventory(invalid / "duplicate-host.xlsx", [ASSETS[0], ASSETS[0]])
    (invalid / "invalid-boolean.xml").write_text(
        '<network><asset hostname="WEB-01" segment="dmz" externally_accessible="maybe"/></network>\n'
    )
    (invalid / "duplicate-key.json").write_text(
        '[{"finding_code":"F-001","finding_code":"F-002"}]\n'
    )
    (invalid / "invalid-days.yaml").write_text("rules:\n  critical: -1\n")
    (invalid / "malformed.pdf").write_bytes(b"%PDF-1.4\nnot a valid PDF\n")
    write_json(
        output / "expected.json",
        {
            "as_of": "2026-12-22",
            "counts": {
                "assets": 4,
                "network_observations": 4,
                "findings": 5,
                "policy_rules": 4,
                "open_findings": 4,
                "open_critical_production": 2,
                "open_overdue": 2,
                "critical_production_overdue": 1,
            },
            "deadlines": {
                "F-001": "2026-12-12",
                "F-002": "2026-12-25",
                "F-003": "2026-12-15",
                "F-004": "2027-01-14",
                "F-005": "2027-01-30",
            },
            "days_overdue": {
                "F-001": 10,
                "F-002": 0,
                "F-003": 7,
                "F-004": 0,
                "F-005": None,
            },
        },
    )
    kinds = {
        "inventory.xlsx": "inventory_xlsx",
        "network.xml": "network_xml",
        "findings.json": "findings_json",
        "patch-policy.yaml": "policy_yaml",
        "assessment.pdf": "pdf",
    }
    entries = []
    for path in sorted(output.rglob("*")):
        if not path.is_file() or path.name in {"manifest.json", "README.md"}:
            continue
        relative = path.relative_to(output).as_posix()
        entries.append(
            {
                "path": relative,
                "sha256": sha256(path.read_bytes()).hexdigest(),
                "size_bytes": path.stat().st_size,
                "document_kind": kinds.get(relative),
                "is_listed": relative
                in {"assessment.pdf", "findings.json", "inventory.xlsx"},
            }
        )
    write_json(
        output / "manifest.json",
        {"fixture_version": 1, "as_of": "2026-12-22", "files": entries},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    generate_fixtures(parser.parse_args().output)
