"""Wave 9 tests: GuardClient SDK hardening (concurrent check/upload, TOCTOU snapshot, sync) and security/transform edge cases."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from aistudio_dataset_guard import (
    GuardClient,
    client,
    lfs,
    manifest,
    snapshot,
    transform,
)
from aistudio_dataset_guard.exceptions import (
    ManifestAuthError,
    PreflightError,
    UsageError,
    VerificationError,
)


def test_sdk_concurrent_check_and_upload_and_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = tmp_path / "sdk_ds"
    ds.mkdir()
    (ds / "a.jsonl").write_bytes(b'{"text":"alpha"}\n')
    (ds / "b.jsonl").write_bytes(b'{"text":"beta"}\n')
    state_file = tmp_path / "sdk.state.json"
    receipt_file = tmp_path / "sdk.receipt.json"

    remote_store: dict[str, tuple[bytes, str]] = {}
    store_lock = threading.Lock()

    def fake_get_contents(
        repo_id: str, repo_path: str, token: str, branch: str = "master"
    ) -> dict[str, Any] | None:
        with store_lock:
            entry = remote_store.get(repo_path)
        if entry is None:
            return None
        raw, sha = entry
        return {"path": repo_path, "sha": sha, "size": len(raw), "is_lfs": False}

    def fake_write_file(
        repo_id: str,
        repo_path: str,
        data: bytes,
        token: str,
        message: str,
        *,
        authorized_remote_sha: str | None = None,
        branch: str = "master",
    ) -> dict[str, Any]:
        sha = client.git_blob_sha(data)
        with store_lock:
            remote_store[repo_path] = (data, sha)
        return {"content": {"path": repo_path, "size": len(data), "sha": sha}}

    def fake_list_entries(
        repo_id: str, token: str, prefix: str = "", branch: str = "master"
    ) -> list[dict[str, str]]:
        with store_lock:
            return [{"path": p, "sha": sha} for p, (_raw, sha) in sorted(remote_store.items())]

    monkeypatch.setattr(client, "get_contents", fake_get_contents)
    monkeypatch.setattr(client, "write_file", fake_write_file)
    monkeypatch.setattr(client, "list_repo_file_entries", fake_list_entries)

    guard = GuardClient("Owner/sdk-repo", token="sdk-secret-123", workers=2, upload_workers=2)

    # Concurrent check finds no remote conflicts initially
    assert guard.check(ds, deep=True, remote=True) == []

    # Concurrent upload with state file & receipt
    uploaded = guard.upload(
        ds,
        verify_after=True,
        state_file=state_file,
        receipt_path=receipt_file,
    )
    assert sorted(uploaded) == ["a.jsonl", "b.jsonl"]
    assert receipt_file.is_file()
    saved_state = json.loads(state_file.read_text(encoding="utf-8"))
    assert sorted(saved_state["completed"].keys()) == ["a.jsonl", "b.jsonl"]

    # Concurrent check now flags both existing remote targets
    conflicts = guard.check(ds, remote=True)
    assert len(conflicts) == 2
    assert all(item.code == "remote_exists" for item in conflicts)

    # Modify one file and add a new one, then run GuardClient.sync(apply=False / apply=True)
    (ds / "b.jsonl").write_bytes(b'{"text":"beta-v2"}\n')
    (ds / "c.jsonl").write_bytes(b'{"text":"gamma"}\n')
    dry_plan = guard.sync(ds, apply=False)
    assert dry_plan.summary() == {"add": 1, "update": 1, "skip": 1, "remote_only": 0}
    assert "c.jsonl" not in remote_store

    sync_receipt = tmp_path / "sync.receipt.json"
    applied_plan = guard.sync(ds, apply=True, verify_after=True, receipt_path=sync_receipt)
    assert applied_plan.summary()["add"] == 1
    assert "c.jsonl" in remote_store
    assert remote_store["b.jsonl"][0] == b'{"text":"beta-v2"}\n'
    assert sync_receipt.is_file()


def test_sdk_sync_rejects_gitattributes_in_local_dir(tmp_path: Path) -> None:
    ds = tmp_path / "bad_sync"
    ds.mkdir()
    (ds / ".gitattributes").write_bytes(b"*.jsonl filter=lfs\n")
    guard = GuardClient("Owner/sdk-repo", token="sdk-secret-123")
    with pytest.raises(PreflightError, match="gitattributes"):
        guard.sync(ds, apply=True)


def test_sdk_concurrent_upload_records_failure_in_state_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = tmp_path / "fail_ds"
    ds.mkdir()
    (ds / "ok.jsonl").write_bytes(b'{"id":1}\n')
    (ds / "boom.jsonl").write_bytes(b'{"id":2}\n')
    state_file = tmp_path / "fail.state.json"

    monkeypatch.setattr(client, "get_contents", lambda *a, **kw: None)

    def flaky_write(
        repo_id: str,
        repo_path: str,
        data: bytes,
        token: str,
        message: str,
        *,
        authorized_remote_sha: str | None = None,
        branch: str = "master",
    ) -> dict[str, Any]:
        if repo_path == "boom.jsonl":
            raise RuntimeError("simulated transient network failure")
        return {"content": {"path": repo_path, "size": len(data)}}

    monkeypatch.setattr(client, "write_file", flaky_write)
    guard = GuardClient("Owner/sdk-repo", token="sdk-secret-123", upload_workers=2)
    with pytest.raises(RuntimeError, match="simulated transient network failure"):
        guard.upload(ds, state_file=state_file, verify_after=False)

    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert "boom.jsonl" in saved["failed"]


def test_manifest_tamper_and_schema_edge_cases(tmp_path: Path) -> None:
    bad_json = tmp_path / "corrupt.json"
    bad_json.write_bytes(b"{not valid json")
    with pytest.raises(ManifestAuthError):
        manifest.load_prefix_manifest(
            bad_json,
            "Owner/repo",
            "data/",
            "0" * 64,
        )

    # Valid manifest written, then verified with mismatched repo_id and mismatched sha256
    good = tmp_path / "prefix.json"
    _path, digest = manifest.write_prefix_manifest(
        good,
        "Owner/repo",
        "data/",
        [{"path": "data/a.jsonl", "sha": "a" * 40}],
    )
    with pytest.raises(ManifestAuthError, match="digest"):
        manifest.load_prefix_manifest(good, "Owner/repo", "data/", "f" * 64)
    with pytest.raises(ManifestAuthError):
        manifest.load_prefix_manifest(good, "Owner/other", "data/", digest)
    # Refuses overwriting existing manifest
    with pytest.raises(UsageError):
        manifest.write_prefix_manifest(good, "Owner/repo", "data/", [])


def test_lfs_rule_matching_and_transform_edge_cases(tmp_path: Path) -> None:
    # Commented and non-LFS lines must not match
    assert not lfs.line_matches_lfs_extensions("# *.jsonl filter=lfs", [".jsonl"])
    assert not lfs.line_matches_lfs_extensions("*.jsonl text eol=lf", [".jsonl"])
    assert lfs.line_matches_lfs_extensions("*.jsonl filter=lfs diff=lfs merge=lfs -text", [".jsonl"])

    # Transform edge cases: ShareGPT <-> OpenAI <-> TSV + strict invalid JSONL + sample validation
    sharegpt_file = tmp_path / "sg.jsonl"
    sharegpt_file.write_bytes(
        b'{"conversations":[{"from":"human","value":"hi"},{"from":"gpt","value":"hello"}]}\n'
    )
    openai_out = tmp_path / "oa.jsonl"
    res = transform.convert_dataset_file(sharegpt_file, openai_out, target_format="openai")
    assert res["records"] == 1
    oa_row = json.loads(openai_out.read_text(encoding="utf-8").strip())
    assert oa_row["messages"][0]["role"] == "user"
    assert oa_row["messages"][1]["role"] == "assistant"

    # Refuse overwrite without force=True
    with pytest.raises(UsageError):
        transform.convert_dataset_file(sharegpt_file, openai_out, target_format="openai", force=False)

    # Convert to TSV and back to JSONL
    tsv_out = tmp_path / "flat.tsv"
    res_tsv = transform.convert_dataset_file(openai_out, tsv_out, target_format="tsv")
    assert res_tsv["records"] == 1

    # filter_jsonl strict mode fails on invalid JSON
    broken = tmp_path / "broken.jsonl"
    broken.write_bytes(b'{"text":"good"}\n{broken\n')
    with pytest.raises(UsageError, match="Invalid JSON"):
        transform.filter_jsonl_file(broken, tmp_path / "out.jsonl", drop_invalid=False)

    # sample validation errors
    with pytest.raises(UsageError):
        transform.sample_dataset_file(sharegpt_file, tmp_path / "s.jsonl", n=0)
    with pytest.raises(UsageError):
        transform.sample_dataset_file(sharegpt_file, tmp_path / "s.jsonl", ratio=1.5)
    with pytest.raises(UsageError):
        transform.sample_dataset_file(sharegpt_file, tmp_path / "s.jsonl", n=1, val_ratio=1.0)


def test_snapshot_validation_rejects_missing_paths(tmp_path: Path) -> None:
    with pytest.raises(PreflightError):
        snapshot.validate_local_upload_root(tmp_path / "does_not_exist")
    with pytest.raises(PreflightError):
        snapshot.validate_local_upload_file(tmp_path / "missing.jsonl")
    assert VerificationError.exit_code == 20
