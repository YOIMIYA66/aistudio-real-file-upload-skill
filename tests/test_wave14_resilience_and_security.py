"""Wave 14 tests: shared rate-limit gate, jittered backoff, same-origin download auth, atomic state/pull, and parallel diff."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from aistudio_dataset_guard import client, lifecycle, receipt
from aistudio_dataset_guard.exceptions import ManifestAuthError, RemoteError, UsageError


class _FakeResp:
    def __init__(
        self,
        status_code: int = 200,
        content: bytes = b"",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}
        self.text = content.decode("utf-8", errors="ignore")

    def json(self) -> Any:
        return {}


def test_rate_limit_gate_and_jittered_backoff_and_timeout_split(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slept: list[float] = []
    monkeypatch.setattr(client.time, "sleep", lambda s: slept.append(s))

    gate = client._RateLimitGate()
    gate.defer(0.25)
    waited = gate.wait()
    assert waited > 0
    assert slept and slept[-1] > 0
    gate.reset()
    assert gate.wait() == 0.0

    # Non-finite / negative deferrals are ignored safely
    gate.defer(float("nan"))
    gate.defer(-1.0)
    assert gate.wait() == 0.0

    # Jittered backoff stays within [0.5 * base, 1.0 * base] and capped at MAX_RETRY_AFTER_SECONDS
    for attempt in (1, 2, 3, 10):
        val = client._backoff_seconds(attempt)
        base = client.BACKOFF_SECONDS * (2 ** (attempt - 1))
        assert 0 < val <= min(base, client.MAX_RETRY_AFTER_SECONDS)
        if base <= client.MAX_RETRY_AFTER_SECONDS:
            assert val >= base * 0.5

    # Timeout split
    assert client._normalize_timeout(180) == (15.0, 180.0)
    assert client._normalize_timeout(5) == (5.0, 5.0)
    assert client._normalize_timeout((3.0, 45.0)) == (3.0, 45.0)


def test_download_bytes_never_leaks_token_to_third_party_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_tokens: list[tuple[str, str | None]] = []

    def fake_get(url: str, token: str | None, *_a: Any, **_kw: Any) -> _FakeResp:
        seen_tokens.append((url, token))
        return _FakeResp(200, content=b"payload")

    monkeypatch.setattr(client, "_get_with_retry", fake_get)

    same_url = f"{client.GIT_BASE_URL.rstrip('/')}/raw/owner/repo/data.jsonl"
    assert client.download_bytes(same_url, "secret-tok") == b"payload"
    assert seen_tokens[-1] == (same_url, "secret-tok")

    third_party_url = "https://cdn.example-storage.invalid/signed/data.jsonl?sig=123"
    assert client.download_bytes(third_party_url, "secret-tok") == b"payload"
    assert seen_tokens[-1] == (third_party_url, None)

    with pytest.raises(RemoteError, match="unsupported or malformed URL"):
        client.download_bytes("file:///etc/passwd", "secret-tok")


def test_pull_dataset_blocks_symlinks_and_concurrent_atomic_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Concurrent pull with workers=4 writes atomically and leaves no .tmp artifacts
    files = {f"part_{i}.jsonl": f'{{"id": {i}}}\n'.encode() for i in range(6)}
    entries = [{"path": name, "sha": client.git_blob_sha(data)} for name, data in files.items()]

    monkeypatch.setattr(client, "list_repo_file_entries", lambda *a, **kw: entries)
    monkeypatch.setattr(
        client,
        "get_contents",
        lambda _repo, path, _tok, **kw: {
            "is_lfs": False,
            "content": "",
            "download_url": f"https://cdn.example.invalid/{path}",
        },
    )
    monkeypatch.setattr(
        client,
        "download_bytes",
        lambda url, _tok, **kw: files[url.rsplit("/", 1)[-1]],
    )

    dest = tmp_path / "pulled"
    result = lifecycle.pull_dataset("Owner/repo", "tok", dest, workers=4)
    assert result["downloaded"] == sorted(files.keys())
    assert not list(dest.glob("*.tmp"))
    for name, expected_bytes in files.items():
        assert (dest / name).read_bytes() == expected_bytes

    # 2. Symlink inside destination is rejected
    outside = tmp_path / "outside.txt"
    outside.write_text("do-not-overwrite", encoding="utf-8")
    link_dest = tmp_path / "linked_dest"
    link_dest.mkdir()
    try:
        os.symlink(outside, link_dest / "part_0.jsonl")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable on this platform")

    with pytest.raises(UsageError, match="symbolic link"):
        lifecycle.pull_dataset("Owner/repo", "tok", link_dest, overwrite=True)
    assert outside.read_text(encoding="utf-8") == "do-not-overwrite"


def test_parallel_diff_snapshots_and_atomic_receipt_symlink_guard(
    tmp_path: Path,
) -> None:
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()
    for i in range(8):
        (dir_a / f"f{i}.jsonl").write_text(f'{{"i": {i}}}\n', encoding="utf-8")
        (dir_b / f"f{i}.jsonl").write_text(
            f'{{"i": {i + (100 if i == 3 else 0)}}}\n', encoding="utf-8"
        )
    (dir_b / "extra.jsonl").write_text('{"extra": true}\n', encoding="utf-8")

    serial = lifecycle.diff_snapshots(dir_a, dir_b, workers=1)
    parallel = lifecycle.diff_snapshots(dir_a, dir_b, workers=4)
    assert parallel == serial
    assert parallel["summary"] == {"added": 1, "removed": 0, "modified": 1, "unchanged": 7}

    # Atomic receipt + state writes and symlink rejection
    lock_file = tmp_path / "dataset.lock.json"
    payload = receipt.build_receipt([(dir_a / "f0.jsonl", "f0.jsonl")], repo_id="Owner/repo")
    written, _digest = receipt.write_receipt(lock_file, payload, force=True)
    assert written.is_file()
    assert not list(tmp_path.glob("*.tmp"))

    state_file = tmp_path / "state.json"
    state = receipt.load_upload_state(state_file, repo_id="Owner/repo", branch="master")
    state["completed"]["f0.jsonl"] = {"sha256": "abc", "size": 10}
    receipt.save_upload_state(state_file, state)
    reloaded = receipt.load_upload_state(state_file, repo_id="Owner/repo", branch="master")
    assert reloaded["completed"]["f0.jsonl"]["sha256"] == "abc"
    assert not list(tmp_path.glob("*.tmp"))

    link_lock = tmp_path / "link.lock.json"
    try:
        os.symlink(lock_file, link_lock)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable on this platform")
    with pytest.raises(ManifestAuthError, match="symbolic link"):
        receipt.load_receipt(link_lock)
    with pytest.raises(ManifestAuthError, match="symbolic link"):
        receipt.write_receipt(link_lock, payload, force=True)
    with pytest.raises(ManifestAuthError, match="symbolic link"):
        receipt.load_upload_state(link_lock, repo_id="Owner/repo", branch="master")
    with pytest.raises(ManifestAuthError, match="symbolic link"):
        receipt.save_upload_state(link_lock, state)
