"""Wave 7 tests: 0-100 readiness audit + HTML report, declarative pipeline, and JSONL corpus filter."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aistudio_dataset_guard import GuardClient, cli, pipeline, transform
from aistudio_dataset_guard.exceptions import PreflightError, UsageError


def test_audit_passing_html_and_failing_secret_score(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clean_dir = tmp_path / "clean_ds"
    clean_dir.mkdir()
    (clean_dir / "train.jsonl").write_bytes(
        b'{"prompt": "hello world", "response": "hi there"}\n'
        b'{"prompt": "second sample", "response": "answer two"}\n'
    )
    html_out = tmp_path / "audit.html"
    sarif_out = tmp_path / "audit.sarif"

    cli.main(["audit", str(clean_dir), "--html", str(html_out), "--sarif", str(sarif_out)])
    out = capsys.readouterr().out
    assert "AUDIT_SCORE\tscore=100/100\tgrade=A+" in out
    assert "AUDIT_OK" in out
    assert html_out.is_file()
    html_text = html_out.read_text(encoding="utf-8")
    assert "READY FOR UPLOAD" in html_text
    assert "Grade A+" in html_text
    assert json.loads(sarif_out.read_text(encoding="utf-8"))["version"] == "2.1.0"

    # Dirty dataset with leaked key fails audit with exit 10
    dirty_dir = tmp_path / "dirty_ds"
    dirty_dir.mkdir()
    leaked = "sk-" + "z9y8x7w6v5u4t3s2r1q0p9o8"
    (dirty_dir / "bad.jsonl").write_bytes(f'{{"text": "{leaked}"}}\n'.encode())
    with pytest.raises(SystemExit) as exc:
        cli.main(["audit", str(dirty_dir)])
    assert exc.value.code == PreflightError.exit_code


def test_declarative_pipeline_dry_run_and_apply_and_sdk(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ds = tmp_path / "ds"
    ds.mkdir()
    # Clean LF + BOM/CRLF to test fix -> scan -> check -> stats -> audit -> lock -> card
    (ds / "train.jsonl").write_bytes(b'\xef\xbb\xbf{"prompt": "hi", "response": "yo"}\r\n')
    html_out = tmp_path / "pipe.html"

    # Dry-run table output
    cli.main(
        [
            "pipeline",
            str(ds),
            "--steps",
            "fix,scan,check,stats,audit,lock,card",
            "--format",
            "table",
        ]
    )
    out = capsys.readouterr().out
    assert "PIPELINE_OK" in out
    assert not (ds / "dataset.lock.json").exists()

    # Apply writes fixed file, lockfile, Dataset Card README, and HTML report
    cli.main(
        [
            "pipeline",
            str(ds),
            "--repo-id",
            "Owner/ds",
            "--steps",
            "fix,scan,check,stats,audit,lock,card",
            "--html",
            str(html_out),
            "--apply",
        ]
    )
    assert (ds / "dataset.lock.json").is_file()
    assert (ds / "README.md").is_file()
    assert html_out.is_file()
    assert (ds / "train.jsonl").read_bytes() == b'{"prompt": "hi", "response": "yo"}\n'

    # SDK audit + run_pipeline
    guard = GuardClient("Owner/ds", token="tok")
    assert guard.audit(ds)["score"] == 100
    res = guard.run_pipeline(ds, steps=["check", "stats"], apply=False)
    assert len(res["steps"]) == 2

    # Invalid step rejected
    with pytest.raises(UsageError):
        pipeline.run_local_pipeline(ds, [], steps=["nonexistent"])


def test_filter_jsonl_corpus_near_dedupe_schema_and_length(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    raw = tmp_path / "raw.jsonl"
    raw.write_bytes(
        b'{"instruction": "Hello, World!", "output": "Answer 1"}\n'
        b'{"instruction": "hello world", "output": "Answer 1"}\n'  # near-duplicate (case/punct)
        b'{"instruction": "ok", "output": ""}\n'  # missing required non-empty output
        b'{"instruction": "x", "output": "y"}\n'  # too short (< min_chars)
        b"{not valid json\n"  # invalid JSONL
        b'{"instruction": "Unique valid prompt", "output": "Detailed response here"}\n'
    )
    out_file = tmp_path / "clean.jsonl"

    cli.main(
        [
            "filter",
            str(raw),
            "--output",
            str(out_file),
            "--min-chars",
            "10",
            "--max-chars",
            "200",
            "--require-keys",
            "instruction,output",
            "--dedupe-normalized",
        ]
    )
    out = capsys.readouterr().out
    assert "FILTER_OK" in out
    assert "kept=2/6" in out
    assert "dropped_invalid=1" in out
    assert "dropped_schema=1" in out
    assert "dropped_length=1" in out
    assert "dropped_dupe=1" in out

    kept_lines = out_file.read_text(encoding="utf-8").splitlines()
    assert len(kept_lines) == 2

    # SDK static method + overwrite refusal + validation
    out2 = tmp_path / "clean2.jsonl"
    res = GuardClient.filter_jsonl(raw, out2, dedupe_normalized=True)
    assert res["kept"] == 4
    with pytest.raises(UsageError):
        transform.filter_jsonl_file(raw, out2, force=False)
    with pytest.raises(UsageError):
        transform.filter_jsonl_file(raw, tmp_path / "x.jsonl", min_chars=50, max_chars=10)
