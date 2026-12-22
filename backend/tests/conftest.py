"""Suite labels are derived from directories; empty selections fail in pytest."""

from pathlib import Path

import pytest


def pytest_collection_modifyitems(items):
    for item in items:
        for suite in ("unit", "integration", "live"):
            if suite in Path(str(item.path)).parts:
                item.add_marker(getattr(pytest.mark, suite))
