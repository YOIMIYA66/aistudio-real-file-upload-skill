"""CLI contract: JSON output shape and deterministic exit codes."""

from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest

from aistudio_dataset_guard import cli, client, verifier
from aistudio_dataset_guard import config as guard_config
from aistudio_dataset_guard.exceptions import (
    ManifestAuthError,
    PreflightError,
    SnapshotDriftError,
    UsageError,
    VerificationError,
)


def run(argv: list[str]) -> tuple[int, str, str]:
    """Run the CLI and return (exit code, stdout, stderr)."""

    out, err = io.StringIO(), io.StringIO()
    code = 0
    with redirect_stdout(out), redirect_stderr(err):
        try:
            cli.main(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
    return code, out.getvalue(), err.getvalue()


def test_version_flag_reports_version() -> None:
    code, out, _err = run(["--version"])
    assert code == 0
    assert out.startswith("aistudio-dataset-guard ")


def test_json_mode_emits_only_one_json_document(tmp_path: Path) -> None:
    (tmp_path / "train.jsonl").write_text("{}\n", encoding="utf-8")
    code, out, _err = run(["check", str(tmp_path), "--json"])
    assert code == 0
    payload = json.loads(out)
    assert payload["status"] == "ok"
    assert payload["code"] == 0
    assert payload["tool"] == "aistudio-dataset-guard"
    assert payload["errors"] == []
    assert [event["event"] for event in payload["events"]] == ["CHECK_LOCAL", "CHECK_OK"]


def test_usage_error_uses_exit_code_two(tmp_path: Path) -> None:
    (tmp_path / "train.jsonl").write_text("{}\n", encoding="utf-8")
    code, _out, err = run(["upload", str(tmp_path), "--repo-id", "bad repo"])
    assert code == UsageError.exit_code == 2
    assert "ERROR:" in err


def test_usage_error_json_report_carries_category(tmp_path: Path) -> None:
    (tmp_path / "train.jsonl").write_text("{}\n", encoding="utf-8")
    code, out, _err = run(["upload", str(tmp_path), "--repo-id", "bad repo", "--json"])
    assert code == 2
    payload = json.loads(out)
    assert payload["status"] == "error"
    assert payload["category"] == "usage"
    assert payload["errors"]


def test_no_arguments_is_a_usage_error() -> None:
    code, _out, err = run([])
    assert code == 2
    assert "no arguments provided" in err


def test_preflight_finding_uses_exit_code_ten(tmp_path: Path) -> None:
    pointer = "version https://git-lfs.github.com/spec/v1\noid sha256:" + "0" * 64 + "\nsize 12\n"
    (tmp_path / "train.jsonl").write_text(pointer, encoding="utf-8")
    code, out, _err = run(["check", str(tmp_path)])
    assert code == PreflightError.exit_code == 10
    assert "CHECK_FINDING" in out


def test_verification_failure_uses_exit_code_twenty(tmp_path: Path) -> None:
    local = tmp_path / "train.jsonl"
    local.write_text("{}\n", encoding="utf-8")
    with (
        patch.object(guard_config, "token_from_env", return_value="token"),
        patch.object(verifier, "verify_file", return_value=False),
        patch.object(cli.lfs, "verify_lfs_rules", return_value=True),
    ):
        code, _out, _err = run(["verify", str(local), "--repo-id", "Owner/repo"])
    assert code == VerificationError.exit_code == 20


def test_snapshot_drift_uses_exit_code_thirty(tmp_path: Path) -> None:
    local = tmp_path / "train.jsonl"
    local.write_bytes(b"original\n")

    def swap_after_preflight(*_args, **_kwargs):
        replacement = tmp_path / "replacement.tmp"
        replacement.write_bytes(b"changed\n")
        replacement.replace(local)
        return {"train.jsonl": None}

    with (
        patch.object(guard_config, "token_from_env", return_value="token"),
        patch.object(verifier, "preflight_upload_targets", side_effect=swap_after_preflight),
        patch.object(client, "write_file") as write_file,
    ):
        code, _out, _err = run(["upload", str(tmp_path), "--repo-id", "Owner/repo"])
    assert code == SnapshotDriftError.exit_code == 30
    write_file.assert_not_called()


def test_manifest_authorization_failure_uses_exit_code_forty(tmp_path: Path) -> None:
    manifest = tmp_path / "cleanup.json"
    manifest.write_text("{}", encoding="utf-8")
    with patch.object(guard_config, "token_from_env", return_value="token"):
        code, _out, _err = run(
            [
                "clean",
                "--repo-id",
                "Owner/repo",
                "--prefix",
                "data/",
                "--manifest",
                str(manifest),
                "--manifest-sha256",
                "0" * 64,
                "--apply",
            ]
        )
    assert code == ManifestAuthError.exit_code == 40


def test_exception_hierarchy_keeps_codes_stable() -> None:
    assert UsageError.exit_code == 2
    assert PreflightError.exit_code == 10
    assert VerificationError.exit_code == 20
    assert SnapshotDriftError.exit_code == 30
    assert ManifestAuthError.exit_code == 40


def test_legacy_flag_interface_still_routes(tmp_path: Path) -> None:
    (tmp_path / "train.jsonl").write_text("{}\n", encoding="utf-8")
    with (
        patch.object(guard_config, "token_from_env", return_value="token"),
        patch.object(client, "get_contents", return_value=None),
    ):
        code, out, _err = run(
            ["--repo-id", "Owner/repo", "--local-dir", str(tmp_path), "--dry-run"]
        )
    assert code == 0
    assert "WOULD_UPLOAD\ttrain.jsonl" in out


@pytest.mark.parametrize("flag", ["--json"])
def test_json_flag_is_accepted_before_subcommand(tmp_path: Path, flag: str) -> None:
    (tmp_path / "train.jsonl").write_text("{}\n", encoding="utf-8")
    code, out, _err = run([flag, "check", str(tmp_path)])
    assert code == 0
    assert json.loads(out)["status"] == "ok"
