"""A failed .gitattributes write must be rolled back to the previewed content."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from unittest.mock import patch

import pytest

from aistudio_dataset_guard import client, lfs
from aistudio_dataset_guard.exceptions import PreflightError

REPO = "Owner/repo"
ORIGINAL = b"*.jsonl filter=lfs diff=lfs merge=lfs -text\n"
CHANGED = b"*.jsonl text\n"


def info(sha: str, content: bytes) -> dict:
    return {"sha": sha, "content": base64.b64encode(content).decode("ascii")}


def test_failed_configuration_write_restores_original(tmp_path: Path) -> None:
    manifest_path = tmp_path / "lfs.json"
    original_info = info("approved-sha", ORIGINAL)
    changed_info = info("changed-sha", CHANGED)
    reads = {"count": 0}

    def fake_get_contents(_repo_id: str, _path: str, _token: str):
        reads["count"] += 1
        return original_info if reads["count"] <= 2 else changed_info

    with patch.object(client, "get_contents", side_effect=fake_get_contents):
        with pytest.raises(PreflightError):
            lfs.remove_lfs_rules(REPO, "token", {".jsonl"}, manifest_path=manifest_path)
        digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()

        writes: list[dict] = []

        def fake_request_json(method: str, url: str, token: str, **kwargs):
            writes.append({"method": method, "url": url, "payload": kwargs.get("json", {})})
            if len(writes) == 1:
                raise RuntimeError("remote write failed after partial apply")
            return {}

        with patch.object(client, "request_json", side_effect=fake_request_json):
            with pytest.raises(RuntimeError):
                lfs.remove_lfs_rules(
                    REPO,
                    "token",
                    {".jsonl"},
                    manifest_path=manifest_path,
                    manifest_sha256=digest,
                    confirm=True,
                    expected_gitattributes_sha="approved-sha",
                )

    assert len(writes) == 2
    restore = writes[1]["payload"]
    assert restore["sha"] == "changed-sha"
    assert base64.b64decode(restore["content"]) == ORIGINAL


def test_successful_write_is_not_rolled_back(tmp_path: Path) -> None:
    manifest_path = tmp_path / "lfs.json"
    original_info = info("approved-sha", ORIGINAL)

    with patch.object(client, "get_contents", return_value=original_info):
        with pytest.raises(PreflightError):
            lfs.remove_lfs_rules(REPO, "token", {".jsonl"}, manifest_path=manifest_path)
        digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()

        writes: list[dict] = []

        def fake_request_json(method: str, url: str, token: str, **kwargs):
            writes.append(kwargs.get("json", {}))
            return {}

        with patch.object(client, "request_json", side_effect=fake_request_json):
            removed = lfs.remove_lfs_rules(
                REPO,
                "token",
                {".jsonl"},
                manifest_path=manifest_path,
                manifest_sha256=digest,
                confirm=True,
                expected_gitattributes_sha="approved-sha",
            )

    assert removed == ["*.jsonl filter=lfs diff=lfs merge=lfs -text"]
    assert len(writes) == 1
