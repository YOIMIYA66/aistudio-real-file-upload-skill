"""Tests for P0 review fixes, deep checks, sync plan, init-card, skip-unchanged, and GuardClient SDK."""

from __future__ import annotations

import base64
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest

from aistudio_dataset_guard import (
    GuardClient,
    cli,
    client,
    config,
    inspector,
    lfs,
    reporters,
)
from aistudio_dataset_guard.exceptions import PreflightError, RemoteError


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with redirect_stdout(out), redirect_stderr(err):
        try:
            cli.main(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
    return code, out.getvalue(), err.getvalue()


def test_top_level_help_lists_all_subcommands() -> None:
    code, out, _err = run_cli(["--help"])
    assert code == 0
    for cmd in ("check", "upload", "verify", "sync", "clean", "init-card", "doctor"):
        assert cmd in out
    assert "--json" in out


def test_help_with_json_does_not_emit_error_json() -> None:
    code, out, _err = run_cli(["--json", "check", "--help"])
    assert code == 0
    assert "invalid arguments" not in out


def test_json_report_redacts_secrets_in_errors(tmp_path: Path) -> None:
    secret = "super-secret-token-987654321"
    reporters.register_secret(secret)

    def boom(*_args, **_kwargs):
        raise RemoteError(f"upstream failed with token {secret} in header")

    (tmp_path / "a.jsonl").write_text("{}\n", encoding="utf-8")
    with (
        patch.object(config, "token_from_env", return_value=secret),
        patch.object(client, "get_contents", side_effect=boom),
    ):
        code, out, _err = run_cli(["check", str(tmp_path), "--repo-id", "Owner/repo", "--json"])
    assert code == 1
    payload = json.loads(out)
    assert secret not in out
    assert "[REDACTED]" in payload["errors"][0]


def test_request_json_wraps_transport_and_json_errors() -> None:
    with patch.object(
        client.requests, "request", side_effect=client.requests.RequestException("timed out")
    ):
        with pytest.raises(RemoteError):
            client.request_json("POST", "https://example.invalid/api", "token", json={})

    class BadJsonResp:
        status_code = 200
        text = "<html>not json</html>"

        def json(self):
            raise ValueError("Expecting value")

    with patch.object(client.requests, "request", return_value=BadJsonResp()):
        with pytest.raises(RemoteError):
            client.request_json("POST", "https://example.invalid/api", "token", json={})


def test_lfs_matcher_handles_tabs_case_and_prefixed_globs() -> None:
    assert lfs.line_matches_lfs_extensions("*.jsonl\tfilter=lfs diff=lfs", {".jsonl"})
    assert lfs.line_matches_lfs_extensions("*.JSONL filter=lfs", {".jsonl"})
    assert lfs.line_matches_lfs_extensions("data/*.csv filter=lfs -text", {".csv"})
    assert not lfs.line_matches_lfs_extensions("# *.jsonl filter=lfs", {".jsonl"})
    assert not lfs.line_matches_lfs_extensions("*.jsonl text", {".jsonl"})


def test_check_validates_repo_id_before_token(tmp_path: Path) -> None:
    (tmp_path / "train.jsonl").write_text("{}\n", encoding="utf-8")
    with patch.object(config, "token_from_env") as token_fn:
        code, _out, _err = run_cli(["check", str(tmp_path), "--repo-id", "invalid repo id"])
    assert code == 2
    token_fn.assert_not_called()


def test_check_flags_gitattributes_inside_local_dir(tmp_path: Path) -> None:
    (tmp_path / ".gitattributes").write_text("*.jsonl filter=lfs\n", encoding="utf-8")
    code, out, _err = run_cli(["check", str(tmp_path)])
    assert code == PreflightError.exit_code == 10
    assert ".gitattributes" in out


def test_check_deep_detects_empty_and_invalid_jsonl(tmp_path: Path) -> None:
    (tmp_path / "empty.jsonl").write_bytes(b"")
    (tmp_path / "broken.jsonl").write_text('{"ok": 1}\n{bad json}\n', encoding="utf-8")
    (tmp_path / "valid.jsonl").write_text('{"ok": 1}\n', encoding="utf-8")

    code, out, _err = run_cli(["check", str(tmp_path), "--deep", "--json"])
    assert code == 10
    payload = json.loads(out)
    findings = [e["fields"]["values"][0] for e in payload["events"] if e["event"] == "CHECK_FINDING"]
    assert any("empty (0 bytes)" in f for f in findings)
    assert any("line 2" in f for f in findings)


def test_doctor_fails_on_server_5xx() -> None:
    class ServerErrResp:
        status_code = 503

    with patch.object(client.requests, "get", return_value=ServerErrResp()):
        code, _out, err = run_cli(["doctor"])
    assert code == 1
    assert "HTTP 503" in err


def test_upload_skip_unchanged_uses_git_blob_sha(tmp_path: Path) -> None:
    same_bytes = b'{"id": 1}\n'
    new_bytes = b'{"id": 2}\n'
    (tmp_path / "same.jsonl").write_bytes(same_bytes)
    (tmp_path / "new.jsonl").write_bytes(new_bytes)
    same_sha = client.git_blob_sha(same_bytes)

    def fake_get(_repo, repo_path, _token):
        if repo_path == "same.jsonl":
            return {"sha": same_sha, "size": len(same_bytes), "is_lfs": False}
        return None

    with (
        patch.object(config, "token_from_env", return_value="token"),
        patch.object(client, "get_contents", side_effect=fake_get),
        patch.object(client, "write_file") as write_file,
    ):
        code, out, _err = run_cli(
            [
                "upload",
                str(tmp_path),
                "--repo-id",
                "Owner/repo",
                "--skip-unchanged",
                "--workers",
                "2",
            ]
        )
    assert code == 0
    assert "SKIPPED_UNCHANGED\tsame.jsonl" in out
    assert "UPLOADED\tnew.jsonl" in out
    assert write_file.call_count == 1
    assert write_file.call_args.args[1] == "new.jsonl"


def test_sync_plan_and_apply(tmp_path: Path) -> None:
    keep_bytes = b'{"k": 1}\n'
    mod_bytes = b'{"k": 2}\n'
    add_bytes = b'{"k": 3}\n'
    (tmp_path / "keep.jsonl").write_bytes(keep_bytes)
    (tmp_path / "mod.jsonl").write_bytes(mod_bytes)
    (tmp_path / "add.jsonl").write_bytes(add_bytes)

    remote_entries = [
        {"path": "keep.jsonl", "sha": client.git_blob_sha(keep_bytes)},
        {"path": "mod.jsonl", "sha": "old-remote-sha"},
        {"path": "legacy.jsonl", "sha": "legacy-sha"},
    ]

    with (
        patch.object(config, "token_from_env", return_value="token"),
        patch.object(client, "list_repo_file_entries", return_value=remote_entries),
        patch.object(client, "write_file") as write_file,
    ):
        code, out, _err = run_cli(["sync", str(tmp_path), "--repo-id", "Owner/repo"])
    assert code == 0
    assert "SYNC_PLAN\tadd=1\tupdate=1\tskip=1\tremote_only=1" in out
    assert "SYNC_DRY_RUN" in out
    write_file.assert_not_called()

    with (
        patch.object(config, "token_from_env", return_value="token"),
        patch.object(client, "list_repo_file_entries", return_value=remote_entries),
        patch.object(client, "write_file") as write_file,
    ):
        code, out, _err = run_cli(["sync", str(tmp_path), "--repo-id", "Owner/repo", "--apply"])
    assert code == 0
    assert write_file.call_count == 2
    uploaded_paths = {call.args[1] for call in write_file.call_args_list}
    assert uploaded_paths == {"add.jsonl", "mod.jsonl"}


def test_init_card_generates_inventory_and_respects_force(tmp_path: Path) -> None:
    data_dir = tmp_path / "dataset"
    data_dir.mkdir()
    (data_dir / "train.jsonl").write_text('{"src": ["hi"], "tgt": ["hello"]}\n{"src": ["a"], "tgt": ["b"]}\n', encoding="utf-8")
    out_file = tmp_path / "README.md"

    code, out, _err = run_cli(
        ["init-card", str(data_dir), "--repo-id", "Owner/my-ds", "--output", str(out_file)]
    )
    assert code == 0
    assert "CARD_WRITTEN" in out
    content = out_file.read_text(encoding="utf-8")
    assert "# my-ds" in content
    assert "| `train.jsonl` | JSONL | 2 |" in content
    assert '"src"' in content

    # Second run without --force must fail preflight
    code2, _out2, _err2 = run_cli(
        ["init-card", str(data_dir), "--output", str(out_file)]
    )
    assert code2 == PreflightError.exit_code == 10

    # With --force it succeeds
    code3, _out3, _err3 = run_cli(
        ["init-card", str(data_dir), "--output", str(out_file), "--force"]
    )
    assert code3 == 0


def test_guard_client_sdk_end_to_end(tmp_path: Path) -> None:
    (tmp_path / "train.jsonl").write_text('{"x": 1}\n', encoding="utf-8")
    sdk = GuardClient("Owner/demo", token="secret-sdk-token", branch="main", workers=2)

    findings = sdk.check(tmp_path, deep=True, remote=False)
    assert findings == []

    card = sdk.generate_card(tmp_path)
    assert "# demo" in card

    raw_bytes = (tmp_path / "train.jsonl").read_bytes()
    with patch.object(
        client,
        "list_repo_file_entries",
        return_value=[{"path": "train.jsonl", "sha": client.git_blob_sha(raw_bytes)}],
    ):
        plan = sdk.plan_sync(tmp_path)
    assert plan.summary() == {"add": 0, "update": 0, "skip": 1, "remote_only": 0}


def test_restore_gitattributes_does_not_mask_original_error_on_transport_failure(tmp_path: Path) -> None:
    original = b"*.jsonl filter=lfs\n"
    info = {"sha": "s1", "content": base64.b64encode(original).decode("ascii")}
    manifest_path = tmp_path / "lfs.json"

    with patch.object(client, "get_contents", return_value=info):
        with pytest.raises(PreflightError):
            lfs.remove_lfs_rules("Owner/repo", "token", {".jsonl"}, manifest_path=manifest_path)
        digest = inspector.client.git_blob_sha(b"")  # sanity call
        assert len(digest) == 40

    real_digest = __import__("hashlib").sha256(manifest_path.read_bytes()).hexdigest()
    with (
        patch.object(client, "get_contents", side_effect=[info, RuntimeError("network down")]),
        patch.object(client, "request_json", side_effect=RuntimeError("primary write failure")),
    ):
        with pytest.raises(RuntimeError, match="primary write failure"):
            lfs.remove_lfs_rules(
                "Owner/repo",
                "token",
                {".jsonl"},
                manifest_path=manifest_path,
                manifest_sha256=real_digest,
                confirm=True,
                expected_gitattributes_sha="s1",
            )
