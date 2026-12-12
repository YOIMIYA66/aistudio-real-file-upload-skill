"""Wave 8 tests: structured JSON Report.data, CLI typo suggestions, policy-as-code gates, concurrent upload + ETA."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from aistudio_dataset_guard import cli, client, formatting, ignore


def _parse_json_report(stdout: str) -> dict[str, Any]:
    lines = [line for line in stdout.splitlines() if line.strip()]
    assert len(lines) == 1
    return json.loads(lines[0])


def test_format_eta_boundaries() -> None:
    assert formatting.format_eta(0, 1000, 1.0) == "ETA --:--"
    assert formatting.format_eta(1000, 1000, 1.0) == "ETA --:--"
    assert formatting.format_eta(500, 1000, 0.0) == "ETA --:--"
    assert formatting.format_eta(500, 1000, 10.0) == "ETA 00:10"
    assert formatting.format_eta(100, 1000, 10.0) == "ETA 01:30"


def test_cli_typo_suggestion_exits_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["--json", "uplaod", "./data"])
    assert exc.value.code == 2
    report = _parse_json_report(capsys.readouterr().out)
    assert report["status"] == "error"
    assert report["category"] == "usage"
    assert "Did you mean: upload?" in report["errors"][0]


def test_cli_unknown_command_without_close_match(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["--json", "zzzznotacommand"])
    assert exc.value.code == 2
    report = _parse_json_report(capsys.readouterr().out)
    assert "Unknown command 'zzzznotacommand'." in report["errors"][0]
    assert "Did you mean" not in report["errors"][0]


def test_structured_json_data_on_stats_audit_diff_filter_pipeline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ds_a = tmp_path / "ds_a"
    ds_b = tmp_path / "ds_b"
    ds_a.mkdir()
    ds_b.mkdir()
    (ds_a / "train.jsonl").write_bytes(
        b'{"text":"hello world dataset"}\n{"text":"second unique sample"}\n'
    )
    (ds_b / "train.jsonl").write_bytes(
        b'{"text":"hello world dataset"}\n{"text":"second unique sample"}\n{"text":"third row"}\n'
    )

    # stats --json
    cli.main(["--json", "stats", str(ds_a)])
    stats_report = _parse_json_report(capsys.readouterr().out)
    assert stats_report["data"]["fileCount"] == 1
    assert stats_report["data"]["jsonlRecords"] == 2

    # audit --json (must not leak _finding_objects)
    cli.main(["--json", "audit", str(ds_a)])
    audit_report = _parse_json_report(capsys.readouterr().out)
    assert audit_report["data"]["score"] == 100
    assert "_finding_objects" not in audit_report["data"]

    # diff --json
    cli.main(["--json", "diff", str(ds_a), str(ds_b)])
    diff_report = _parse_json_report(capsys.readouterr().out)
    assert diff_report["data"]["summary"]["modified"] == 1

    # filter --json
    out_jsonl = tmp_path / "filtered.jsonl"
    cli.main(
        [
            "--json",
            "filter",
            str(ds_b / "train.jsonl"),
            "--output",
            str(out_jsonl),
            "--min-chars",
            "10",
        ]
    )
    filter_report = _parse_json_report(capsys.readouterr().out)
    assert filter_report["data"]["kept"] == 2
    assert filter_report["data"]["droppedLength"] == 1

    # pipeline --json
    cli.main(["--json", "pipeline", str(ds_a), "--steps", "check,stats,audit"])
    pipe_report = _parse_json_report(capsys.readouterr().out)
    assert len(pipe_report["data"]["steps"]) == 3


def test_policy_as_code_config_gates_check_and_audit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ds = tmp_path / "policy_ds"
    ds.mkdir()
    # Create a JSONL file with CRLF line ending (produces a warning in --deep and docks audit score)
    (ds / "train.jsonl").write_bytes(b'{"text":"line one"}\r\n{"text":"line two"}\r\n')
    (ds / ".aistudio-guard.toml").write_bytes(
        b'repo_id = "Owner/policy-repo"\n'
        b"fail_on_warning = true\n"
        b"min_audit_score = 99\n"
        b"upload_workers = 2\n"
    )

    cfg = ignore.load_project_config(ds)
    assert cfg.fail_on_warning is True
    assert cfg.min_audit_score == 99
    assert cfg.upload_workers == 2

    # check --deep fails because policy sets fail_on_warning = true
    with pytest.raises(SystemExit) as exc:
        cli.main(["--json", "check", str(ds), "--deep"])
    assert exc.value.code == 10
    chk_report = _parse_json_report(capsys.readouterr().out)
    assert chk_report["data"]["failOnWarning"] is True
    assert len(chk_report["data"]["warnings"]) >= 1

    # audit fails because score < min_audit_score (99) from .aistudio-guard.toml
    with pytest.raises(SystemExit) as exc2:
        cli.main(["--json", "audit", str(ds)])
    assert exc2.value.code == 10
    aud_report = _parse_json_report(capsys.readouterr().out)
    assert aud_report["data"]["score"] < 99

    # CLI flag --min-score overrides project policy
    cli.main(["--json", "audit", str(ds), "--min-score", "50"])
    aud_ok = _parse_json_report(capsys.readouterr().out)
    assert aud_ok["status"] == "ok"


def test_concurrent_upload_workers_with_state_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ds = tmp_path / "multi_ds"
    ds.mkdir()
    for idx in range(4):
        (ds / f"part_{idx}.jsonl").write_bytes(f'{{"idx":{idx}}}\n'.encode())
    state_file = tmp_path / "upload.state.json"

    monkeypatch.setenv("AISTUDIO_ACCESS_TOKEN", "fake-token-wave8")
    monkeypatch.setattr(client, "get_contents", lambda *a, **kw: None)

    uploaded_lock = threading.Lock()
    uploaded_paths: list[str] = []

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
        with uploaded_lock:
            uploaded_paths.append(repo_path)
        return {"content": {"path": repo_path, "size": len(data)}}

    monkeypatch.setattr(client, "write_file", fake_write)

    cli.main(
        [
            "upload",
            str(ds),
            "--repo-id",
            "Owner/concurrent-ds",
            "--upload-workers",
            "2",
            "--state-file",
            str(state_file),
        ]
    )
    out = capsys.readouterr().out
    assert len(uploaded_paths) == 4
    assert sorted(uploaded_paths) == [f"part_{i}.jsonl" for i in range(4)]
    assert out.count("UPLOADED\t") == 4

    saved_state = json.loads(state_file.read_text(encoding="utf-8"))
    assert len(saved_state["completed"]) == 4
    assert saved_state["failed"] == {}
