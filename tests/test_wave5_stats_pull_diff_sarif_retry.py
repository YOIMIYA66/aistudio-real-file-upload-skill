"""Wave 5 tests: stats profiler, guarded pull, snapshot diff, SARIF 2.1.0, and adaptive write retry."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from aistudio_dataset_guard import (
    GuardClient,
    cli,
    client,
    formatting,
    lifecycle,
    profiler,
)
from aistudio_dataset_guard.exceptions import PreflightError, UsageError, VerificationError


def _fake_resp(
    status_code: int = 200,
    payload: object = None,
    text: str = "",
    content: bytes = b"",
    headers: dict[str, str] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        status_code=status_code,
        json=lambda: payload,
        text=text,
        content=content,
        headers=headers or {},
    )


# ---------------------------------------------------------------------------
# stats subcommand & profiler.profile_dataset
# ---------------------------------------------------------------------------


def test_stats_jsonl_and_csv_markdown_table_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ds = tmp_path / "ds"
    ds.mkdir()
    (ds / "train.jsonl").write_bytes(
        b'{"messages": [{"role": "user", "content": "\xe4\xbd\xa0\xe5\xa5\xbd hello"}]}\n'
        b'{"messages": [{"role": "user", "content": "\xe4\xbd\xa0\xe5\xa5\xbd hello"}]}\n'
        b'{"prompt": "test prompt", "tags": ["a", "b"]}\n'
        b"{bad json\n"
    )
    (ds / "meta.csv").write_bytes(b"id,label,note\n1,pos,\n2,neg,ok\n3,only_two\n")

    # Markdown format
    cli.main(["stats", str(ds), "--format", "markdown"])
    md = capsys.readouterr().out
    assert "# Dataset Profile" in md
    assert "train.jsonl" in md
    assert "meta.csv" in md
    assert "tokens" in md

    # Table format
    cli.main(["stats", str(ds), "--format", "table"])
    tbl = capsys.readouterr().out
    assert ".jsonl" in tbl and ".csv" in tbl

    # JSON format + SDK
    cli.main(["--json", "stats", str(ds)])
    rep = json.loads(capsys.readouterr().out)
    assert rep["status"] == "ok"

    guard = GuardClient("Owner/ds", token="tok")
    prof = guard.stats(ds)
    assert prof["jsonlRecords"] == 4
    assert prof["jsonlDuplicates"] == 1
    assert prof["estimatedTokens"] > 0
    assert prof["tabularRows"] == 3
    assert "markdown" in profiler.render_stats_markdown(prof).lower() or "# Dataset Profile" in profiler.render_stats_markdown(prof)


# ---------------------------------------------------------------------------
# pull subcommand & lifecycle.pull_dataset
# ---------------------------------------------------------------------------


def test_pull_incremental_concurrent_and_lfs_blocking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dest = tmp_path / "local_copy"
    dest.mkdir()
    a_bytes = b'{"a": 1}\n'
    b_bytes = b'{"b": 2}\n'
    a_sha = client.git_blob_sha(a_bytes)
    b_sha = client.git_blob_sha(b_bytes)

    # Pre-seed a.jsonl with matching SHA so pull skips it incrementally
    (dest / "a.jsonl").write_bytes(a_bytes)

    monkeypatch.setenv("AISTUDIO_ACCESS_TOKEN", "tok-pull")
    monkeypatch.setattr(
        client,
        "list_repo_file_entries",
        lambda *a, **kw: [
            {"path": "a.jsonl", "sha": a_sha},
            {"path": "sub/b.jsonl", "sha": b_sha},
            {"path": ".gitattributes", "sha": "ga"},
        ],
    )
    monkeypatch.setattr(
        client,
        "get_contents",
        lambda repo, path, token, **kw: {
            "is_lfs": False,
            "content": base64.b64encode(b_bytes).decode("ascii"),
        },
    )

    # Dry-run table
    cli.main(["pull", str(dest), "--repo-id", "Owner/ds", "--dry-run", "--format", "table"])
    out = capsys.readouterr().out
    assert "WOULD_PULL" in out and "SKIP_UNCHANGED" in out
    assert not (dest / "sub" / "b.jsonl").exists()

    # Real pull
    cli.main(["pull", str(dest), "--repo-id", "Owner/ds", "--workers", "2"])
    out = capsys.readouterr().out
    assert "PULLED\tsub/b.jsonl" in out
    assert "PULL_SKIPPED\ta.jsonl" in out
    assert (dest / "sub" / "b.jsonl").read_bytes() == b_bytes

    # Refuses overwrite when local file differs and --overwrite is not set
    (dest / "sub" / "b.jsonl").write_bytes(b"modified locally\n")
    with pytest.raises(UsageError):
        lifecycle.pull_dataset("Owner/ds", "tok", dest, overwrite=False)

    # Blocks is_lfs=True remote file
    monkeypatch.setattr(
        client,
        "get_contents",
        lambda *a, **kw: {"is_lfs": True, "content": ""},
    )
    with pytest.raises(VerificationError):
        lifecycle.pull_dataset("Owner/ds", "tok", dest, overwrite=True)

    # Blocks LFS pointer bytes even if is_lfs is False
    pointer = b"version https://git-lfs.github.com/spec/v1\noid sha256:" + b"0" * 64 + b"\nsize 10\n"
    monkeypatch.setattr(
        client,
        "get_contents",
        lambda *a, **kw: {
            "is_lfs": False,
            "content": base64.b64encode(pointer).decode("ascii"),
        },
    )
    with pytest.raises(VerificationError):
        lifecycle.pull_dataset("Owner/ds", "tok", dest, overwrite=True)


def test_pull_download_url_fallback_and_sha_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dest = tmp_path / "dl"
    data = b"large-file-payload\n"
    sha = client.git_blob_sha(data)

    monkeypatch.setattr(
        client,
        "list_repo_file_entries",
        lambda *a, **kw: [{"path": "big.txt", "sha": sha}],
    )
    monkeypatch.setattr(
        client,
        "get_contents",
        lambda *a, **kw: {"is_lfs": False, "content": "", "download_url": "https://dl.example/big.txt"},
    )
    monkeypatch.setattr(
        client,
        "_get_with_retry",
        lambda *a, **kw: _fake_resp(200, content=data),
    )

    guard = GuardClient("Owner/ds", token="tok")
    res = guard.pull(dest)
    assert res["downloaded"] == ["big.txt"]
    assert (dest / "big.txt").read_bytes() == data

    # Remove local file so pull fetches again; SHA mismatch must raise VerificationError
    (dest / "big.txt").unlink()
    monkeypatch.setattr(
        client,
        "_get_with_retry",
        lambda *a, **kw: _fake_resp(200, content=b"corrupted"),
    )
    with pytest.raises(VerificationError):
        guard.pull(dest, overwrite=True)


# ---------------------------------------------------------------------------
# diff subcommand & lifecycle.diff_snapshots
# ---------------------------------------------------------------------------


def test_diff_directories_and_lockfiles(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    v1 = tmp_path / "v1"
    v2 = tmp_path / "v2"
    v1.mkdir()
    v2.mkdir()
    (v1 / "same.jsonl").write_bytes(b'{"s": 1}\n')
    (v1 / "changed.jsonl").write_bytes(b'{"c": 1}\n')
    (v1 / "removed.jsonl").write_bytes(b'{"r": 1}\n')

    (v2 / "same.jsonl").write_bytes(b'{"s": 1}\n')
    (v2 / "changed.jsonl").write_bytes(b'{"c": 123456}\n')
    (v2 / "added.jsonl").write_bytes(b'{"a": 1}\n')

    cli.main(["diff", str(v1), str(v2), "--format", "table"])
    out = capsys.readouterr().out
    assert "ADDED" in out and "REMOVED" in out and "MODIFIED" in out

    # Compare lockfile v1 against dir v2 via SDK
    guard = GuardClient("Owner/ds", token="tok")
    lock_v1 = tmp_path / "v1.lock.json"
    guard.write_lock(v1, lock_v1, force=True)
    diff_res = guard.diff(lock_v1, v2)
    assert diff_res["summary"] == {"added": 1, "removed": 1, "modified": 1, "unchanged": 1}


# ---------------------------------------------------------------------------
# check --sarif + --fail-on-warning
# ---------------------------------------------------------------------------


def test_check_sarif_and_fail_on_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ds = tmp_path / "ds"
    ds.mkdir()
    # CRLF + UTF-8 BOM triggers warnings (not errors) under check --deep
    (ds / "warn.jsonl").write_bytes(b'\xef\xbb\xbf{"k": 1}\r\n')
    sarif_out = tmp_path / "report.sarif"

    # Without --fail-on-warning: exits 0 and writes valid SARIF 2.1.0
    cli.main(["check", str(ds), "--deep", "--sarif", str(sarif_out)])
    assert sarif_out.is_file()
    doc = json.loads(sarif_out.read_text(encoding="utf-8"))
    assert doc["version"] == "2.1.0"
    assert len(doc["runs"][0]["results"]) >= 1

    # With --fail-on-warning: exits 10 (PreflightError)
    with pytest.raises(SystemExit) as exc:
        cli.main(["check", str(ds), "--deep", "--fail-on-warning"])
    assert exc.value.code == PreflightError.exit_code


# ---------------------------------------------------------------------------
# Adaptive write retry + idempotent recovery + throughput formatter
# ---------------------------------------------------------------------------


def test_write_file_retry_and_idempotent_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client.time, "sleep", lambda _s: None)
    data = b'{"ok": true}\n'
    sha = client.git_blob_sha(data)

    # Case 1: 429 with Retry-After succeeds on attempt 2
    calls = {"n": 0}

    def fake_req(method: str, url: str, **kw: object) -> SimpleNamespace:
        calls["n"] += 1
        if calls["n"] == 1:
            return _fake_resp(429, {}, headers={"Retry-After": "1"})
        return _fake_resp(201, {"content": {"sha": sha}})

    monkeypatch.setattr(client, "_http_request", fake_req)
    client.write_file("Owner/ds", "a.jsonl", data, "tok", "upload")
    assert calls["n"] == 2

    # Case 2: All attempts return 503, but server actually committed the exact blob -> idempotent success
    monkeypatch.setattr(
        client,
        "_http_request",
        lambda *a, **kw: _fake_resp(503, {}, text="gateway timeout"),
    )
    monkeypatch.setattr(
        client,
        "get_contents",
        lambda *a, **kw: {"sha": sha},
    )
    client.write_file("Owner/ds", "a.jsonl", data, "tok", "upload")

    assert formatting.format_throughput(2 * 1024 * 1024, 2.0) == "1.00 MiB/s"
    assert formatting.format_throughput(100, 0.0) == "-"
