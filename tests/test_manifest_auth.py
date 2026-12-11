"""Manifest authorization: every tampering or scope violation must be refused."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from aistudio_dataset_guard import manifest
from aistudio_dataset_guard.exceptions import ManifestAuthError, UsageError

REPO = "Owner/repo"
PREFIX = "data/"
ENTRIES = [{"path": "data/a.jsonl", "sha": "sha-a"}, {"path": "data/b.jsonl", "sha": "sha-b"}]


def build_prefix_manifest(tmp_path: Path) -> tuple[Path, str]:
    path = tmp_path / "prefix.json"
    _resolved, digest = manifest.write_prefix_manifest(path, REPO, PREFIX, ENTRIES)
    return path, digest


def rewrite(path: Path, mutate) -> str:
    payload = json.loads(path.read_text(encoding="utf-8"))
    mutate(payload)
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def test_valid_manifest_loads(tmp_path: Path) -> None:
    path, digest = build_prefix_manifest(tmp_path)
    entries = manifest.load_prefix_manifest(path, REPO, PREFIX, digest)
    assert [entry["path"] for entry in entries] == ["data/a.jsonl", "data/b.jsonl"]


def test_digest_mismatch_is_refused(tmp_path: Path) -> None:
    path, _digest = build_prefix_manifest(tmp_path)
    with pytest.raises(ManifestAuthError):
        manifest.load_prefix_manifest(path, REPO, PREFIX, "0" * 64)


def test_malformed_digest_is_refused(tmp_path: Path) -> None:
    path, _digest = build_prefix_manifest(tmp_path)
    with pytest.raises(ManifestAuthError):
        manifest.load_prefix_manifest(path, REPO, PREFIX, "not-a-digest")


def test_repository_mismatch_is_refused(tmp_path: Path) -> None:
    path, digest = build_prefix_manifest(tmp_path)
    with pytest.raises(ManifestAuthError):
        manifest.load_prefix_manifest(path, "Other/repo", PREFIX, digest)


def test_prefix_mismatch_is_refused(tmp_path: Path) -> None:
    path, digest = build_prefix_manifest(tmp_path)
    with pytest.raises(ManifestAuthError):
        manifest.load_prefix_manifest(path, REPO, "other/", digest)


def test_path_escaping_the_prefix_is_refused(tmp_path: Path) -> None:
    path, _digest = build_prefix_manifest(tmp_path)
    digest = rewrite(path, lambda payload: payload["entries"][0].update({"path": "other/a.jsonl"}))
    with pytest.raises(ManifestAuthError):
        manifest.load_prefix_manifest(path, REPO, PREFIX, digest)


def test_duplicate_entries_are_refused(tmp_path: Path) -> None:
    path, _digest = build_prefix_manifest(tmp_path)
    digest = rewrite(path, lambda payload: payload["entries"].append(dict(payload["entries"][0])))
    with pytest.raises(ManifestAuthError):
        manifest.load_prefix_manifest(path, REPO, PREFIX, digest)


def test_unknown_schema_is_refused(tmp_path: Path) -> None:
    path, _digest = build_prefix_manifest(tmp_path)
    digest = rewrite(path, lambda payload: payload.update({"schemaVersion": 99}))
    with pytest.raises(ManifestAuthError):
        manifest.load_prefix_manifest(path, REPO, PREFIX, digest)


def test_missing_manifest_is_a_usage_error(tmp_path: Path) -> None:
    with pytest.raises(UsageError):
        manifest.load_prefix_manifest(tmp_path / "absent.json", REPO, PREFIX, "0" * 64)


def test_existing_manifest_is_never_overwritten(tmp_path: Path) -> None:
    path, _digest = build_prefix_manifest(tmp_path)
    with pytest.raises(UsageError):
        manifest.write_prefix_manifest(path, REPO, PREFIX, ENTRIES)


def test_backslash_manifest_requires_backslash_paths(tmp_path: Path) -> None:
    path = tmp_path / "backslash.json"
    _resolved, digest = manifest.write_backslash_manifest(
        path, REPO, [{"path": "nested\\train.jsonl", "sha": "sha-a"}]
    )
    assert manifest.load_backslash_manifest(path, REPO, digest)

    digest = rewrite(
        path, lambda payload: payload["entries"][0].update({"path": "nested/train.jsonl"})
    )
    with pytest.raises(ManifestAuthError):
        manifest.load_backslash_manifest(path, REPO, digest)
