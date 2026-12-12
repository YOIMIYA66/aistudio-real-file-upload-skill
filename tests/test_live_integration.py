"""Opt-in live integration tests against Baidu AI Studio.

Skipped by default in CI and local pytest runs. To run before a release:

    AISTUDIO_LIVE_TEST=1 AISTUDIO_ACCESS_TOKEN=... AISTUDIO_LIVE_REPO_ID=Owner/repo \
        pytest -m live -v
"""

from __future__ import annotations

import os

import pytest

from aistudio_dataset_guard import GuardClient, cli

LIVE_ENABLED = os.environ.get("AISTUDIO_LIVE_TEST") == "1"
LIVE_REPO_ID = os.environ.get("AISTUDIO_LIVE_REPO_ID", "").strip()
LIVE_TOKEN = os.environ.get("AISTUDIO_ACCESS_TOKEN", "").strip()

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        not (LIVE_ENABLED and LIVE_REPO_ID and LIVE_TOKEN),
        reason="Set AISTUDIO_LIVE_TEST=1, AISTUDIO_ACCESS_TOKEN, and AISTUDIO_LIVE_REPO_ID to run live tests.",
    ),
]


def test_live_doctor_probes_repo(capsys: pytest.CaptureFixture[str]) -> None:
    cli.main(["doctor", "--repo-id", LIVE_REPO_ID])
    out = capsys.readouterr().out
    assert "DOCTOR_OK" in out
    assert LIVE_REPO_ID in out


def test_live_ls_lists_remote_entries() -> None:
    guard = GuardClient(LIVE_REPO_ID, token=LIVE_TOKEN)
    entries = guard.ls()
    assert isinstance(entries, list)
    for entry in entries:
        assert "path" in entry and "sha" in entry
