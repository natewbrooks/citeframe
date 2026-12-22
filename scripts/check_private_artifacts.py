"""Reject tracked private design artifacts before publication."""

from pathlib import Path
import re
import subprocess


def check_private_artifacts() -> list[str]:
    paths = subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")
    violations = []
    for name in filter(None, paths):
        path = Path(name)
        if ".private" in path.parts or re.search(
            r"engineering[_ -]plan|(^|[/_. -])erd([/_. -]|$)", name, re.I
        ):
            violations.append(name)
            continue
        if path.suffix.lower() in {".md", ".mmd", ".txt", ".html", ".sql"}:
            if re.search(r"\berDiagram\b", path.read_text(errors="replace")):
                violations.append(name)
    return violations


if __name__ == "__main__":
    violations = check_private_artifacts()
    if violations:
        raise SystemExit("Private artifacts detected: " + ", ".join(violations))
    print("Private-artifact check passed")
