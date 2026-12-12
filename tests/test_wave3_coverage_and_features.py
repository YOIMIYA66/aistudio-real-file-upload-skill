"""Tests for Wave 3 features (init, remote lock verification, deep CSV/JSONL checks) and SDK/client coverage."""

from __future__ import annotations

import base64
import io
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest

from aistudio_dataset_guard import (
    GuardClient,
    cli,
    client,
    config,
    formatting,
    inspector,
    lfs,
    reporters,
)
from aistudio_dataset_guard.exceptions import (
    PreflightError,
    UsageError,
    VerificationError,
)


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with redirect_stdout(out), redirect_stderr(err):
        try:
            cli.main(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
    return code, out.getvalue(), err.getvalue()


def test_init_scaffolds_config_and_guardignore_and_guards_overwrite(tmp_path: Path) -> None:
    code, out, _err = run_cli(
        ["init", str(tmp_path), "--repo-id", "Owner/new-ds", "--branch", "main", "--workers", "6"]
    )
    assert code == 0
    assert "INIT_CONFIG\t" in out
    assert "INIT_IGNORE\t" in out
    cfg_text = (tmp_path / ".aistudio-guard.toml").read_text(encoding="utf-8")
    assert 'repo_id = "Owner/new-ds"' in cfg_text
    assert 'branch = "main"' in cfg_text
    assert "workers = 6" in cfg_text
    assert (tmp_path / ".guardignore").is_file()

    # Second run without --force fails preflight
    code2, _out2, _err2 = run_cli(["init", str(tmp_path), "--repo-id", "Owner/new-ds"])
    assert code2 == PreflightError.exit_code == 10

    # With --force succeeds
    code3, _out3, _err3 = run_cli(
        ["init", str(tmp_path), "--repo-id", "Owner/new-ds", "--force"]
    )
    assert code3 == 0


def test_lock_verify_remote_passes_and_detects_drifts(tmp_path: Path) -> None:
    ds = tmp_path / "ds"
    ds.mkdir()
    a_bytes = b'{"id": 1}\n'
    b_bytes = b'{"id": 2}\n'
    (ds / "a.jsonl").write_bytes(a_bytes)
    (ds / "b.jsonl").write_bytes(b_bytes)
    lock_file = tmp_path / "dataset.lock.json"

    code, _out, _err = run_cli(
        ["lock", str(ds), "--output", str(lock_file), "--repo-id", "Owner/ds"]
    )
    assert code == 0

    matching_remote = [
        {"path": "a.jsonl", "sha": client.git_blob_sha(a_bytes)},
        {"path": "b.jsonl", "sha": client.git_blob_sha(b_bytes)},
        {"path": ".gitattributes", "sha": "attrs-sha"},
    ]
    with (
        patch.object(config, "token_from_env", return_value="token"),
        patch.object(client, "list_repo_file_entries", return_value=matching_remote),
    ):
        code_ok, out_ok, _err_ok = run_cli(["lock", "--verify", str(lock_file), "--remote"])
    assert code_ok == 0
    assert "LOCK_REMOTE_OK\t2 remote file(s) match lockfile" in out_ok

    drifted_remote = [
        {"path": "a.jsonl", "sha": "tampered-sha"},
        {"path": "extra.jsonl", "sha": "extra-sha"},
    ]
    with (
        patch.object(config, "token_from_env", return_value="token"),
        patch.object(client, "list_repo_file_entries", return_value=drifted_remote),
    ):
        code_bad, out_bad, _err_bad = run_cli(["lock", "--verify", str(lock_file), "--remote"])
    assert code_bad == VerificationError.exit_code == 20
    assert "LOCK_DRIFT\tmodified_remote\ta.jsonl" in out_bad
    assert "LOCK_DRIFT\tmissing_remote\tb.jsonl" in out_bad
    assert "LOCK_DRIFT\textra_remote\textra.jsonl" in out_bad


def test_deep_check_csv_mismatch_bom_crlf_duplicates_and_table_format(tmp_path: Path) -> None:
    (tmp_path / "bad.csv").write_text("col1,col2\na,b\nonly_one\n", encoding="utf-8")
    (tmp_path / "warn.jsonl").write_bytes(
        client.UTF8_BOM + b'{"a": 1}\r\n{"a": 1}\r\n'
    )
    (tmp_path / "bad.json").write_text("{not valid json", encoding="utf-8")
    (tmp_path / "bad_utf8.txt").write_bytes(b"\xff\xfe\x00")

    code, out, _err = run_cli(["check", str(tmp_path), "--deep", "--format", "table"])
    assert code == PreflightError.exit_code == 10
    assert "SEVERITY" in out
    assert "CSV column mismatch" in out
    assert "UTF-8 BOM" in out
    assert "CRLF" in out
    assert "duplicate record" in out
    assert "invalid JSON" in out
    assert "invalid UTF-8" in out


def test_doctor_with_repo_id_probe() -> None:
    class OkResp:
        status_code = 200

    with (
        patch.dict("os.environ", {config.TOKEN_ENV: "secret-tok"}),
        patch.object(client.requests, "get", return_value=OkResp()),
        patch.object(client, "get_contents", return_value={"sha": "abc"}),
    ):
        code, out, _err = run_cli(["doctor", "--repo-id", "Owner/repo"])
    assert code == 0
    assert "DOCTOR\trepo\tOwner/repo\tbranch=master\tgitattributes=present" in out
    assert "DOCTOR_OK" in out


def test_sdk_full_lifecycle_upload_verify_check_and_remote_lock(tmp_path: Path) -> None:
    (tmp_path / "train.jsonl").write_text('{"x": 1}\n', encoding="utf-8")
    (tmp_path / "dev.jsonl").write_text('{"x": 2}\n', encoding="utf-8")
    receipt_path = tmp_path / "out-receipt.json"
    sdk = GuardClient("Owner/sdk-ds", token="tok", branch="main", workers=2)

    # Remote check with existing file & LFS rule
    attrs = {"sha": "a1", "content": base64.b64encode(b"*.jsonl filter=lfs\n").decode("ascii")}
    with patch.object(
        client,
        "get_contents",
        side_effect=[attrs, {"sha": "s-dev"}, None],
    ):
        findings = sdk.check(tmp_path, remote=True)
    codes = {f.code for f in findings}
    assert "remote_lfs_rule" in codes
    assert "remote_exists" in codes

    # Dry-run upload
    with patch.object(client, "get_contents", return_value=None):
        planned = sdk.upload(tmp_path, dry_run=True)
    assert sorted(planned) == ["dev.jsonl", "train.jsonl"]

    # Real upload + verify + receipt on custom branch
    def fake_get_after(_repo, path, _token, branch="master"):
        if path == ".gitattributes":
            return {"sha": "a2", "content": ""}
        data = (tmp_path / path).read_bytes()
        return {"sha": client.git_blob_sha(data), "size": len(data), "is_lfs": False, "content": ""}

    with (
        patch.object(
            client,
            "get_contents",
            side_effect=[None, None, fake_get_after("", "dev.jsonl", ""), fake_get_after("", "train.jsonl", ""), {"sha": "a2", "content": ""}],
        ),
        patch.object(client, "write_file") as write_file,
    ):
        uploaded = sdk.upload(
            tmp_path, verify_after=True, receipt_path=receipt_path
        )
    assert sorted(uploaded) == ["dev.jsonl", "train.jsonl"]
    assert write_file.call_count == 2
    assert receipt_path.is_file()

    # Remote lock verify via SDK
    remote_entries = [
        {"path": "dev.jsonl", "sha": client.git_blob_sha((tmp_path / "dev.jsonl").read_bytes())},
        {"path": "train.jsonl", "sha": client.git_blob_sha((tmp_path / "train.jsonl").read_bytes())},
    ]
    with patch.object(client, "list_repo_file_entries", return_value=remote_entries):
        assert sdk.verify_remote_lock(receipt_path) == []

    # Standalone verify() failure raises VerificationError
    with (
        patch.object(client, "get_contents", return_value=None),
        patch.object(lfs, "verify_lfs_rules", return_value=True),
    ):
        with pytest.raises(VerificationError):
            sdk.verify(tmp_path)


def test_inspector_concurrent_verify_and_preflight_edge_cases(tmp_path: Path) -> None:
    a = tmp_path / "a.jsonl"
    b = tmp_path / "b.jsonl"
    a.write_bytes(b"123\n")
    b.write_bytes(b"4567\n")
    files = [(a, "a.jsonl"), (b, "b.jsonl")]

    with patch.object(
        client,
        "get_contents",
        side_effect=[
            {"size": 4, "is_lfs": False, "content": ""},
            {"size": 999, "is_lfs": False, "content": ""},
        ],
    ):
        failures = inspector.verify_files("Owner/repo", files, "token", workers=2)
    assert failures == 1

    with patch.object(client, "get_contents", return_value=[{"type": "file"}]):
        with pytest.raises(PreflightError):
            inspector.preflight_upload_targets("Owner/repo", "token", [(a, "a.jsonl")], False)


def test_client_helpers_and_formatting_edge_cases() -> None:
    assert formatting.human_bytes(None) == "-"
    assert formatting.human_bytes(2048) == "2.00 KiB"
    with pytest.raises(ValueError):
        formatting.generate_completion("fish")

    # Retry-After capped at MAX_RETRY_AFTER_SECONDS
    class BigRetry:
        headers = {"Retry-After": "9999"}

    assert client._parse_retry_after(BigRetry()) == client.MAX_RETRY_AFTER_SECONDS

    class BadRetry:
        headers = {"Retry-After": "not-a-number"}

    assert client._parse_retry_after(BadRetry()) is None

    # client.list_repo_files & delete helpers delegate properly
    with patch.object(client, "list_repo_file_entries", return_value=[{"path": "a.jsonl", "sha": "s1"}]):
        assert client.list_repo_files("Owner/repo", "token") == ["a.jsonl"]

    with patch.object(client, "request_json") as req:
        client.delete_file_at_sha("Owner/repo", "a.jsonl", "s1", "token", "msg", branch="main")
        client.delete_exact_file_at_sha("Owner/repo", "a\\b.jsonl", "s1", "token", "msg", branch="main")
    assert req.call_count == 2
    assert req.call_args_list[0].kwargs["json"]["branch"] == "main"

    # GuardClient requires repo_id when no config found
    with patch.object(reporters, "error"):
        with pytest.raises(UsageError):
            GuardClient(config_dir=Path("/"))
