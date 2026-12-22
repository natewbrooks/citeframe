"""Temporary assertion to verify that the PR checker rejects failures."""


def test_ci_failure_probe():
    assert False, "Intentional DI-03 checker verification; remove before merge"
