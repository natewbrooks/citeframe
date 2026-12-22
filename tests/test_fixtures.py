"""Validate committed bytes and independently recompute the synthetic snapshot."""

import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path

import yaml
from openpyxl import load_workbook
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from scripts.generate_fixtures import generate_fixtures

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


class FixtureTests(unittest.TestCase):
    def test_manifest_and_reproducible_bytes(self):
        manifest = json.loads((FIXTURES / "manifest.json").read_text())
        self.assertEqual(manifest["fixture_version"], 1)
        entries = {entry["path"]: entry for entry in manifest["files"]}
        self.assertEqual(len(entries), len(manifest["files"]))
        self.assertEqual(
            {name for name, item in entries.items() if item["document_kind"]},
            {
                "assessment.pdf",
                "inventory.xlsx",
                "network.xml",
                "findings.json",
                "patch-policy.yaml",
            },
        )
        self.assertEqual(
            {name for name, item in entries.items() if item["is_listed"]},
            {"assessment.pdf", "inventory.xlsx", "findings.json"},
        )
        with tempfile.TemporaryDirectory() as directory:
            generate_fixtures(Path(directory))
            self.assertEqual(
                (Path(directory) / "manifest.json").read_bytes(),
                (FIXTURES / "manifest.json").read_bytes(),
            )
            for name, item in entries.items():
                with self.subTest(name=name):
                    data = (FIXTURES / name).read_bytes()
                    self.assertEqual(sha256(data).hexdigest(), item["sha256"])
                    self.assertEqual(len(data), item["size_bytes"])
                    self.assertEqual(data, (Path(directory) / name).read_bytes())

    def test_logical_content_and_deadlines(self):
        expected = json.loads((FIXTURES / "expected.json").read_text())
        workbook = load_workbook(
            FIXTURES / "inventory.xlsx", read_only=True, data_only=True
        )
        try:
            rows = list(workbook["Assets"].values)
        finally:
            workbook.close()
        self.assertEqual(rows[0], ("hostname", "environment", "owner", "os"))
        assets = {row[0]: dict(zip(rows[0], row)) for row in rows[1:]}
        self.assertEqual(len(assets), 4)
        self.assertEqual(assets["WEB-01"]["owner"], "Infrastructure")
        network = ET.parse(FIXTURES / "network.xml").getroot()
        self.assertEqual(len(network), 4)
        self.assertEqual({node.attrib["hostname"] for node in network}, set(assets))
        self.assertEqual(
            {
                node.attrib["hostname"]: node.attrib["externally_accessible"]
                for node in network
            },
            {"WEB-01": "true", "DB-01": "false", "API-01": "true", "DEV-01": "false"},
        )
        rules = yaml.safe_load((FIXTURES / "patch-policy.yaml").read_text())["rules"]
        self.assertEqual(rules, {"critical": 7, "high": 14, "medium": 30, "low": 90})
        findings = json.loads((FIXTURES / "findings.json").read_text())
        self.assertEqual(len(findings), 5)
        self.assertEqual(
            len({(row["hostname"], row["finding_code"]) for row in findings}), 5
        )
        as_of = date.fromisoformat(expected["as_of"])
        overdue = []
        critical_production = []
        for row in findings:
            due = date.fromisoformat(row["discovered_on"]) + timedelta(
                days=rules[row["severity"]]
            )
            code = row["finding_code"]
            self.assertEqual(due.isoformat(), expected["deadlines"][code])
            days = max(0, (as_of - due).days) if row["status"] == "open" else None
            self.assertEqual(days, expected["days_overdue"][code])
            if row["status"] == "open":
                if days > 0:
                    overdue.append(code)
                if (
                    row["severity"] == "critical"
                    and assets[row["hostname"]]["environment"] == "production"
                ):
                    critical_production.append(code)
        self.assertEqual(overdue, ["F-001", "F-003"])
        self.assertEqual(critical_production, ["F-001", "F-002"])
        self.assertEqual(
            expected["counts"],
            {
                "assets": len(assets),
                "network_observations": len(network),
                "findings": len(findings),
                "policy_rules": len(rules),
                "open_findings": sum(row["status"] == "open" for row in findings),
                "open_critical_production": len(critical_production),
                "open_overdue": len(overdue),
                "critical_production_overdue": len(
                    set(overdue) & set(critical_production)
                ),
            },
        )
        reader = PdfReader(FIXTURES / "assessment.pdf")
        self.assertEqual(len(reader.pages), 2)
        for index, page in enumerate(reader.pages, 1):
            self.assertIn(f"Page {index}", page.extract_text())
        self.assertIn("within 7 calendar days", reader.pages[0].extract_text())
        self.assertIn("10 days overdue", reader.pages[1].extract_text())

    def test_invalid_examples_have_intended_defects(self):
        workbook = load_workbook(
            FIXTURES / "invalid/duplicate-host.xlsx", read_only=True
        )
        try:
            rows = list(workbook["Assets"].values)
            self.assertEqual(rows[1], rows[2])
        finally:
            workbook.close()
        node = ET.parse(FIXTURES / "invalid/invalid-boolean.xml").getroot()[0]
        self.assertEqual(node.attrib["externally_accessible"], "maybe")
        pairs = json.loads(
            (FIXTURES / "invalid/duplicate-key.json").read_text(),
            object_pairs_hook=list,
        )
        self.assertEqual(
            [key for key, value in pairs[0]], ["finding_code", "finding_code"]
        )
        self.assertLess(
            yaml.safe_load((FIXTURES / "invalid/invalid-days.yaml").read_text())[
                "rules"
            ]["critical"],
            1,
        )
        with self.assertRaises(PdfReadError):
            PdfReader(FIXTURES / "invalid/malformed.pdf")


if __name__ == "__main__":
    unittest.main()
