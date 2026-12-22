"""Exercise publication guards in an isolated Git index."""

from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check_private_artifacts.py"


class PrivateArtifactTests(unittest.TestCase):
    def test_public_docs_pass_and_private_design_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(["git", "init", "-q", directory], check=True)
            doc = Path(directory) / "architecture.md"
            for content, success in [
                ("Plain-text architecture", True),
                ("```mermaid\nerDiagram\n```", False),
            ]:
                doc.write_text(content)
                subprocess.run(["git", "add", "."], cwd=directory, check=True)
                result = subprocess.run(
                    ["python", str(SCRIPT)], cwd=directory, capture_output=True
                )
                self.assertEqual(result.returncode == 0, success)
            doc.write_text("Plain-text architecture")
            (Path(directory) / "DocIntel_Engineering_Plan.md").write_text("private")
            subprocess.run(["git", "add", "."], cwd=directory, check=True)
            result = subprocess.run(
                ["python", str(SCRIPT)], cwd=directory, capture_output=True
            )
            self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
