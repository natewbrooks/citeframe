"""Small valid inputs for each curated kind."""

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
