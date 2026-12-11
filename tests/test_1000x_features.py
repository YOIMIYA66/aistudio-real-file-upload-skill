"""Tests for project TOML config, .guardignore, ls, lock/receipts, table output, Retry-After, and completions."""

from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from aistudio_dataset_guard import (
    GuardClient,
    cli,
    client,
    config,
    ignore,
)
from aistudio_dataset_guard.exceptions import VerificationError


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with redirect_stdout(out), redirect_stderr(err):
        try:
            cli.main(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
    return code, out.getvalue(), err.getvalue()


def test_toml_config_discovery_and_minimal_parser(tmp_path: Path) -> None:
    cfg = tmp_path / ".aistudio-guard.toml"
    cfg.write_text(
        'repo_id = "Owner/from-config"\n'
        'branch = "main"\n'
        "workers = 6\n"
        "skip_unchanged = true\n"
        'ignore = ["*.tmp", ".DS_Store", "cache/"]\n',
        encoding="utf-8",
    )
    sub = tmp_path / "nested" / "data"
    sub.mkdir(parents=True)

    loaded = ignore.load_project_config(sub)
    assert loaded.source == cfg.resolve()
    assert loaded.repo_id == "Owner/from-config"
    assert loaded.branch == "main"
    assert loaded.workers == 6
    assert loaded.skip_unchanged is True
    assert loaded.ignore == ("*.tmp", ".DS_Store", "cache/")

    # Also verify Python 3.9/3.10 fallback parser produces identical values
    parsed = ignore._parse_toml_minimal(cfg.read_text(encoding="utf-8"))
    assert parsed["repo_id"] == "Owner/from-config"
    assert parsed["workers"] == 6
    assert parsed["skip_unchanged"] is True
    assert parsed["ignore"] == ["*.tmp", ".DS_Store", "cache/"]


def test_guardignore_and_exclude_filtering(tmp_path: Path) -> None:
    (tmp_path / ".guardignore").write_text("# comment\n*.tmp\ncache/\n", encoding="utf-8")
    (tmp_path / "train.jsonl").write_text('{"a": 1}\n', encoding="utf-8")
    (tmp_path / "scratch.tmp").write_text("junk", encoding="utf-8")
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "state.json").write_text("{}", encoding="utf-8")
    (tmp_path / "notes.bak").write_text("backup", encoding="utf-8")

    code, out, _err = run_cli(["check", str(tmp_path), "--exclude", "*.bak", "--deep"])
    assert code == 0
    assert "CHECK_LOCAL\t1 file(s)" in out
    assert "IGNORED\tscratch.tmp" in out
    assert "IGNORED\tnotes.bak" in out


def test_ls_subcommand_tab_table_and_json() -> None:
    entries = [
        {"path": "data/train.jsonl", "sha": "aaa111222333"},
        {"path": "README.md", "sha": "bbb444555666"},
    ]
    with (
        patch.object(config, "token_from_env", return_value="token"),
        patch.object(client, "list_repo_file_entries", return_value=entries),
    ):
        code, out, _err = run_cli(["ls", "--repo-id", "Owner/repo"])
        assert code == 0
        assert "LS_SUMMARY\trepo=Owner/repo\tbranch=master\tfiles=2" in out
        assert "LS_FILE\tdata/train.jsonl\tsha=aaa111222333" in out

        code2, out2, _err2 = run_cli(["ls", "--repo-id", "Owner/repo", "--format", "table"])
        assert code2 == 0
        assert "PATH" in out2 and "GIT_BLOB_SHA" in out2
        assert "data/train.jsonl" in out2

        code3, out3, _err3 = run_cli(["ls", "--repo-id", "Owner/repo", "--json"])
        assert code3 == 0
        payload = json.loads(out3)
        assert payload["status"] == "ok"
        assert any(e["event"] == "LS_FILE" for e in payload["events"])


def test_lock_create_and_verify_drift(tmp_path: Path) -> None:
    ds = tmp_path / "ds"
    ds.mkdir()
    (ds / "train.jsonl").write_text('{"id": 1}\n', encoding="utf-8")
    lock_file = tmp_path / "dataset.lock.json"

    code, out, _err = run_cli(["lock", str(ds), "--output", str(lock_file), "--repo-id", "Owner/ds"])
    assert code == 0
    assert "LOCK_WRITTEN" in out
    assert "LOCK_SHA256" in out
    assert lock_file.is_file()

    # Clean verify passes
    code_ok, out_ok, _err_ok = run_cli(["lock", str(ds), "--verify", str(lock_file)])
    assert code_ok == 0
    assert "LOCK_OK" in out_ok

    # Mutate file & add extra file -> verify fails with exit code 20
    (ds / "train.jsonl").write_text('{"id": 999}\n', encoding="utf-8")
    (ds / "extra.jsonl").write_text('{"id": 2}\n', encoding="utf-8")
    code_bad, out_bad, _err_bad = run_cli(["lock", str(ds), "--verify", str(lock_file)])
    assert code_bad == VerificationError.exit_code == 20
    assert "LOCK_DRIFT\tmodified\ttrain.jsonl" in out_bad
    assert "LOCK_DRIFT\textra\textra.jsonl" in out_bad


def test_upload_with_receipt_and_project_config(tmp_path: Path) -> None:
    (tmp_path / ".aistudio-guard.toml").write_text(
        'repo_id = "Owner/auto-repo"\nworkers = 2\n', encoding="utf-8"
    )
    ds = tmp_path / "data"
    ds.mkdir()
    (ds / "a.jsonl").write_text('{"x": 1}\n', encoding="utf-8")
    receipt_file = tmp_path / "upload-receipt.json"

    with (
        patch.object(config, "token_from_env", return_value="token"),
        patch.object(client, "get_contents", return_value=None),
        patch.object(client, "write_file") as write_file,
    ):
        # Notice: --repo-id omitted! Resolved automatically from .aistudio-guard.toml
        code, out, _err = run_cli(["upload", str(ds), "--receipt", str(receipt_file)])
    assert code == 0
    assert write_file.call_count == 1
    assert "RECEIPT\t" in out
    assert "RECEIPT_SHA256\t" in out
    data = json.loads(receipt_file.read_text(encoding="utf-8"))
    assert data["repoId"] == "Owner/auto-repo"
    assert data["files"][0]["status"] == "uploaded"


def test_sync_table_format_and_completion_scripts(tmp_path: Path) -> None:
    (tmp_path / "a.jsonl").write_bytes(b'{"a":1}\n')
    with (
        patch.object(config, "token_from_env", return_value="token"),
        patch.object(client, "list_repo_file_entries", return_value=[]),
    ):
        code, out, _err = run_cli(["sync", str(tmp_path), "--repo-id", "Owner/repo", "--format", "table"])
    assert code == 0
    assert "ACTION" in out and "ADD" in out and "a.jsonl" in out

    for shell in ("bash", "zsh", "powershell"):
        c, script, _e = run_cli(["completion", shell])
        assert c == 0
        assert "aistudio-guard" in script


def test_retry_after_header_and_streaming_git_blob_sha(tmp_path: Path) -> None:
    class RateLimitResp:
        status_code = 429
        headers = {"Retry-After": "2"}
        text = "rate limited"

        def json(self):
            return {}

    class OkResp:
        status_code = 200
        headers = {}

        def json(self):
            return {"sha": "ok"}

    with (
        patch.object(client.requests, "get", side_effect=[RateLimitResp(), OkResp()]),
        patch.object(client.time, "sleep") as sleep,
    ):
        res = client.get_contents("Owner/repo", "a.jsonl", "token")
    assert res == {"sha": "ok"}
    sleep.assert_called_once_with(2.0)

    sample = tmp_path / "sample.bin"
    payload = b"hello world\n" * 1000
    sample.write_bytes(payload)
    assert client.git_blob_sha_file(sample, chunk_size=128) == client.git_blob_sha(payload)


def test_sdk_with_project_config_ls_and_lock(tmp_path: Path) -> None:
    (tmp_path / ".aistudio-guard.toml").write_text(
        'repo_id = "Owner/sdk-repo"\nignore = ["*.tmp"]\n', encoding="utf-8"
    )
    (tmp_path / "train.jsonl").write_text('{"ok": true}\n', encoding="utf-8")
    (tmp_path / "drop.tmp").write_text("ignored", encoding="utf-8")

    sdk = GuardClient(token="tok", config_dir=tmp_path)
    assert sdk.repo_id == "Owner/sdk-repo"

    with patch.object(client, "list_repo_file_entries", return_value=[{"path": "train.jsonl", "sha": "s1"}]):
        assert len(sdk.ls()) == 1

    lock_path = tmp_path / "lock.json"
    written, digest = sdk.write_lock(tmp_path, lock_path)
    assert written == lock_path.resolve()
    assert len(digest) == 64
    assert sdk.verify_lock(tmp_path, lock_path) == []
