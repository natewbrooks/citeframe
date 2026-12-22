"""Bounded subprocess helper and lock key derivation."""

import sys
import time
from uuid import UUID

import pytest
from app.workflow import SubprocessTimeout, run_bounded, workspace_key


def test_workspace_key_is_stable_signed_int4():
    key = workspace_key(UUID("ffffffff-0000-0000-0000-000000000000"))
    assert key == -1
    assert key == workspace_key(UUID("ffffffff-0000-0000-0000-000000000000"))


def test_run_bounded_returns_output():
    result = run_bounded([sys.executable, "-c", "print('ok')"], 10)
    assert (result.returncode, result.stdout) == (0, b"ok\n")


def test_run_bounded_kills_child_tree_on_timeout():
    code = "import subprocess,sys,time;subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);time.sleep(60)"
    started = time.monotonic()
    with pytest.raises(SubprocessTimeout):
        run_bounded([sys.executable, "-c", code], 1)
    assert time.monotonic() - started < 10
