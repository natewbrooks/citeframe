"""Small valid inputs for each curated kind."""

import hashlib
import io
import json

from openpyxl import Workbook


def inventory(*hosts):
    book = Workbook()
    sheet = book.active
    sheet.title = "Assets"
    sheet.append(["hostname", "environment", "owner", "os"])
    for host in hosts:
        sheet.append([host, "production", "Ops", "Linux"])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def network(*hosts):
    items = "".join(
        f'<asset hostname="{h}" segment="dmz" externally_accessible="true"/>'
        for h in hosts
    )
    return f"<network>{items}</network>".encode()


def findings(*pairs):
    return json.dumps(
        [
            {
                "finding_code": code,
                "hostname": host,
                "title": "Title",
                "severity": "critical",
                "discovered_on": "2026-12-05",
                "status": "open",
            }
            for host, code in pairs
        ]
    ).encode()


POLICY = b"rules:\n  critical: 7\n  high: 14\n"


def write_fixtures(directory):
    """Write a small manifest, expected counts and four canonical files."""
    files = {
        "findings.json": ("findings_json", findings(("WEB-01", "F-1"))),
        "inventory.xlsx": ("inventory_xlsx", inventory("WEB-01")),
        "network.xml": ("network_xml", network("WEB-01")),
        "patch-policy.yaml": ("policy_yaml", POLICY),
        "expected.json": (
            None,
            json.dumps(
                {
                    "counts": {
                        "assets": 1,
                        "network_observations": 1,
                        "findings": 1,
                        "policy_rules": 2,
                    }
                }
            ).encode(),
        ),
    }
    directory.mkdir(exist_ok=True)
    entries = []
    for name, (kind, data) in files.items():
        (directory / name).write_bytes(data)
        entries.append(
            {
                "path": name,
                "sha256": hashlib.sha256(data).hexdigest(),
                "document_kind": kind,
                "is_listed": name in ("findings.json", "inventory.xlsx"),
            }
        )
    (directory / "manifest.json").write_text(json.dumps({"files": entries}))
    return entries
