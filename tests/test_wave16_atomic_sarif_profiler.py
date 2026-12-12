"""Wave 16 tests: unified atomic_write_bytes, SARIF startLine regions, streaming BOM-safe parallel profiler, and CSP HTML."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from aistudio_dataset_guard import models, paths, pipeline, profiler, sarif, snapshot
from aistudio_dataset_guard.exceptions import UsageError


def test_atomic_write_bytes_guards_symlinks_and_missing_parent(tmp_path: Path) -> None:
    target = tmp_path / "out.txt"
    written = paths.atomic_write_bytes(target, b"hello\n")
    assert written == target.resolve()
    assert target.read_bytes() == b"hello\n"
    assert not list(tmp_path.glob("*.tmp"))

    with pytest.raises(UsageError, match="parent directory not found"):
        paths.atomic_write_bytes(tmp_path / "missing_dir" / "out.txt", b"x")

    link = tmp_path / "link.txt"
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable on this platform")
    with pytest.raises(UsageError, match="symbolic link"):
        paths.atomic_write_bytes(link, b"clobber")
    assert target.read_bytes() == b"hello\n"


def test_sarif_extracts_start_line_regions_and_writes_atomically(tmp_path: Path) -> None:
    findings = [
        models.HealthFinding(
            path="train.jsonl",
            severity="error",
            code="secret_github_token",
            message="line 42: detected secret_github_token (ghp...99)",
        ),
        models.HealthFinding(
            path="train.jsonl",
            severity="warning",
            code="utf8_bom",
            message="File begins with a UTF-8 BOM.",
        ),
    ]
    doc = sarif.build_sarif_report(findings)
    results = doc["runs"][0]["results"]
    assert results[0]["locations"][0]["physicalLocation"]["region"] == {"startLine": 42}
    assert "region" not in results[1]["locations"][0]["physicalLocation"]

    out = tmp_path / "report.sarif"
    sarif.write_sarif_report(out, doc)
    assert out.is_file()
    assert not list(tmp_path.glob("*.tmp"))


def test_profiler_bom_jsonl_streaming_csv_parallel_and_csp_html(tmp_path: Path) -> None:
    bom_jsonl = tmp_path / "a.jsonl"
    bom_jsonl.write_bytes(b'\xef\xbb\xbf{"text": "hello"}\n{"text": "world"}\n')
    csv_file = tmp_path / "b.csv"
    csv_file.write_bytes(b"\xef\xbb\xbfid,text\r\n1,alpha\r\n2,\r\n")

    files = snapshot.iter_files(tmp_path)
    serial = profiler.profile_dataset(files, workers=1)
    parallel = profiler.profile_dataset(files, workers=4)
    assert parallel == serial
    assert serial["files"][0]["profile"]["validRecords"] == 2
    assert serial["files"][0]["profile"]["invalidRecords"] == 0
    assert serial["files"][1]["profile"]["rows"] == 2
    assert serial["files"][1]["profile"]["columns"][1]["emptyCount"] == 1

    audit = pipeline.compute_readiness_audit(files)
    html_text = pipeline.render_audit_html(audit)
    assert 'http-equiv="Content-Security-Policy"' in html_text
    assert "default-src 'none'; style-src 'unsafe-inline';" in html_text
