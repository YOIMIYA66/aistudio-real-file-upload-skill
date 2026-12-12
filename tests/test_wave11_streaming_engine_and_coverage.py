"""Wave 11 tests: O(1)-memory streaming dual-hasher, offset-indexed concurrent uploads, and manifest/client hardening."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from aistudio_dataset_guard import (
    GuardClient,
    cli,
    client,
    dual_hash_file,
    manifest,
    receipt,
    sha256_file,
)
from aistudio_dataset_guard.exceptions import ManifestAuthError


def test_streaming_sha256_and_dual_hash_match_in_memory_across_small_chunks(tmp_path: Path) -> None:
    payload = (b"line-with-utf8-\xe4\xb8\xad\xe6\x96\x87\n" * 300) + b"tail-bytes"
    target = tmp_path / "chunked.jsonl"
    target.write_bytes(payload)

    # Use tiny chunk_size=17 to force hundreds of chunk boundaries
    assert sha256_file(target, chunk_size=17) == receipt.sha256_bytes(payload)
    size, sha256_hex, git_sha = dual_hash_file(target, chunk_size=17)
    assert size == len(payload)
    assert sha256_hex == receipt.sha256_bytes(payload)
    assert git_sha == client.git_blob_sha(payload)


def test_parallel_build_receipt_and_fast_path_size_drift(tmp_path: Path) -> None:
    ds = tmp_path / "lock_ds"
    ds.mkdir()
    files: list[tuple[Path, str]] = []
    for idx in range(6):
        p = ds / f"shard_{idx}.jsonl"
        p.write_bytes(f'{{"shard":{idx},"payload":"{"x" * (idx + 10)}"}}\n'.encode())
        files.append((p, f"shard_{idx}.jsonl"))

    seq = receipt.build_receipt(files, repo_id="Owner/repo", workers=1)
    par = receipt.build_receipt(files, repo_id="Owner/repo", workers=4)
    assert seq["files"] == par["files"]
    assert seq["totalBytes"] == par["totalBytes"]

    # Size-change triggers fast-path drift without false pass
    (ds / "shard_0.jsonl").write_bytes(b'{"shard":0,"payload":"longer-payload-here"}\n')
    # Same-size byte flip triggers sha256 drift
    orig_1 = (ds / "shard_1.jsonl").read_bytes()
    (ds / "shard_1.jsonl").write_bytes(orig_1.replace(b"x", b"y", 1))

    drifts = receipt.verify_against_lock(files, par)
    by_path = {d["path"]: d["detail"] for d in drifts}
    assert "size expected=" in by_path["shard_0.jsonl"]
    assert "sha256 expected=" in by_path["shard_1.jsonl"]


def test_offset_indexed_concurrent_upload_preserves_exact_payloads_cli_and_sdk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = tmp_path / "offset_ds"
    ds.mkdir()
    expected: dict[str, bytes] = {}
    for idx in range(8):
        name = f"file_{idx:02d}.jsonl"
        raw = (f'{{"id":{idx},"data":"' + ("a" * (500 + idx * 137)) + '"}\n').encode()
        (ds / name).write_bytes(raw)
        expected[name] = raw

    monkeypatch.setenv("AISTUDIO_ACCESS_TOKEN", "wave11-token")
    monkeypatch.setattr(client, "get_contents", lambda *a, **kw: None)

    captured: dict[str, bytes] = {}
    cap_lock = threading.Lock()

    def fake_write(
        repo_id: str,
        repo_path: str,
        data: bytes,
        token: str,
        message: str,
        *,
        authorized_remote_sha: str | None = None,
        branch: str = "master",
    ) -> dict[str, Any]:
        with cap_lock:
            captured[repo_path] = data
        return {"content": {"path": repo_path, "size": len(data)}}

    monkeypatch.setattr(client, "write_file", fake_write)

    # 1. CLI concurrent upload with --upload-workers 3
    cli.main(["upload", str(ds), "--repo-id", "Owner/offset-cli", "--upload-workers", "3"])
    assert captured == expected

    # 2. SDK concurrent upload with upload_workers=3
    captured.clear()
    guard = GuardClient("Owner/offset-sdk", token="wave11-token", upload_workers=3)
    uploaded = guard.upload(ds, verify_after=False)
    assert sorted(uploaded) == sorted(expected.keys())
    assert captured == expected


def test_backslash_and_lfs_manifest_tamper_guards(tmp_path: Path) -> None:
    bs_path = tmp_path / "backslash.json"
    _p, digest = manifest.write_backslash_manifest(
        bs_path,
        "Owner/repo",
        [{"path": "dir\\train.jsonl", "sha": "b" * 40}],
    )
    loaded = manifest.load_backslash_manifest(bs_path, "Owner/repo", digest)
    assert loaded == [{"path": "dir\\train.jsonl", "sha": "b" * 40}]
    with pytest.raises(ManifestAuthError):
        manifest.load_backslash_manifest(bs_path, "Owner/wrong", digest)

    lfs_path = tmp_path / "lfs.json"
    _lp, lfs_digest = manifest.write_lfs_rule_manifest(
        lfs_path,
        "Owner/repo",
        "c" * 40,
        {".jsonl"},
        ["*.jsonl filter=lfs"],
        b"",
    )
    with pytest.raises(ManifestAuthError):
        manifest.load_lfs_rule_manifest(lfs_path, "Owner/wrong", lfs_digest)
