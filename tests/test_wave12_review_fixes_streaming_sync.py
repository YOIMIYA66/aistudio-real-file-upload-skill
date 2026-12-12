"""Wave 12 tests: atomic TOCTOU snapshot in CLI sync, concurrent sync --upload-workers, structured sync --json data, and parallel lock --workers."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from aistudio_dataset_guard import cli, client, inspector, lifecycle


def test_cli_sync_snapshots_before_first_write_blocking_toctou_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = tmp_path / "sync_race"
    ds.mkdir()
    (ds / "a.jsonl").write_bytes(b'{"id":1}\n')
    victim = ds / "z.jsonl"
    victim.write_bytes(b'{"id":2}\n')

    monkeypatch.setenv("AISTUDIO_ACCESS_TOKEN", "wave12-token")
    orig_build = inspector.build_sync_plan

    def swap_after_plan(
        repo_id: str,
        token: str,
        files: list[tuple[Path, str]],
        *,
        branch: str = "master",
        workers: int = 1,
    ) -> Any:
        plan = orig_build(repo_id, token, files, branch=branch, workers=workers)
        replacement = tmp_path / "swap.tmp"
        replacement.write_bytes(b'{"tampered":true}\n')
        replacement.replace(victim)
        return plan

    monkeypatch.setattr(client, "list_repo_file_entries", lambda *a, **kw: [])
    monkeypatch.setattr(inspector, "build_sync_plan", swap_after_plan)

    writes: list[str] = []
    monkeypatch.setattr(
        client, "write_file", lambda _r, rp, *_a, **_kw: writes.append(rp)
    )

    with pytest.raises(SystemExit) as exc:
        cli.main(["sync", str(ds), "--repo-id", "Owner/sync-race", "--apply"])
    assert exc.value.code == 30  # SnapshotDriftError
    assert writes == []  # zero remote writes occurred before drift was caught


def test_cli_sync_concurrent_upload_workers_and_structured_json_data(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ds = tmp_path / "sync_multi"
    ds.mkdir()
    expected: dict[str, bytes] = {}
    for idx in range(4):
        name = f"shard_{idx}.jsonl"
        raw = f'{{"shard":{idx}}}\n'.encode()
        (ds / name).write_bytes(raw)
        expected[name] = raw

    monkeypatch.setenv("AISTUDIO_ACCESS_TOKEN", "wave12-token")
    monkeypatch.setattr(client, "list_repo_file_entries", lambda *a, **kw: [])

    captured: dict[str, bytes] = {}
    lock = threading.Lock()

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
        with lock:
            captured[repo_path] = data
        return {"content": {"path": repo_path, "size": len(data)}}

    monkeypatch.setattr(client, "write_file", fake_write)

    cli.main(
        [
            "--json",
            "sync",
            str(ds),
            "--repo-id",
            "Owner/sync-multi",
            "--apply",
            "--upload-workers",
            "2",
        ]
    )
    report = json.loads(capsys.readouterr().out.strip())
    assert report["status"] == "ok"
    assert report["data"]["applied"] is True
    assert report["data"]["summary"]["add"] == 4
    assert captured == expected


def test_cli_lock_workers_and_streaming_diff_snapshots(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ds_a = tmp_path / "dir_a"
    ds_b = tmp_path / "dir_b"
    ds_a.mkdir()
    ds_b.mkdir()
    for idx in range(4):
        (ds_a / f"f{idx}.jsonl").write_bytes(f'{{"v":{idx}}}\n'.encode())
        (ds_b / f"f{idx}.jsonl").write_bytes(f'{{"v":{idx}}}\n'.encode())
    (ds_b / "f2.jsonl").write_bytes(b'{"v":2,"updated":true}\n')
    (ds_b / "extra.jsonl").write_bytes(b'{"new":1}\n')

    lock_1 = tmp_path / "lock1.json"
    lock_4 = tmp_path / "lock4.json"
    cli.main(["lock", str(ds_a), "--workers", "1", "--output", str(lock_1)])
    capsys.readouterr()
    cli.main(["lock", str(ds_a), "--workers", "4", "--output", str(lock_4)])
    capsys.readouterr()

    d1 = json.loads(lock_1.read_text(encoding="utf-8"))
    d4 = json.loads(lock_4.read_text(encoding="utf-8"))
    assert d1["files"] == d4["files"]

    diff = lifecycle.diff_snapshots(ds_a, ds_b)
    assert diff["summary"] == {"added": 1, "removed": 0, "modified": 1, "unchanged": 3}
