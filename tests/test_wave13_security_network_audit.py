"""Wave 13 tests: dedicated extreme network failure and security boundary audit for client.py, lfs.py, and manifest.py."""

from __future__ import annotations

import base64
import datetime as dt
import email.utils
import os
from pathlib import Path
from typing import Any

import pytest

from aistudio_dataset_guard import client, lfs, manifest
from aistudio_dataset_guard.exceptions import ManifestAuthError, RemoteError


class _FakeResp:
    def __init__(
        self,
        status_code: int = 200,
        json_value: Any = None,
        headers: dict[str, str] | None = None,
        text: str = "",
    ) -> None:
        self.status_code = status_code
        self._json_value = json_value
        self.headers = headers or {}
        self.text = text

    def json(self) -> Any:
        if isinstance(self._json_value, Exception):
            raise self._json_value
        return self._json_value


def test_client_retry_after_handles_http_date_and_rejects_nan_inf() -> None:
    future = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=5)
    http_date = email.utils.format_datetime(future, usegmt=True)
    parsed = client._parse_retry_after(_FakeResp(429, headers={"Retry-After": http_date}))
    assert parsed is not None
    assert 0.0 <= parsed <= client.MAX_RETRY_AFTER_SECONDS

    assert client._parse_retry_after(_FakeResp(429, headers={"Retry-After": "nan"})) is None
    assert client._parse_retry_after(_FakeResp(429, headers={"Retry-After": "inf"})) is None
    assert client._parse_retry_after(_FakeResp(429, headers={"Retry-After": "-5"})) is None
    assert client._parse_retry_after(_FakeResp(429, headers={"Retry-After": "999"})) == client.MAX_RETRY_AFTER_SECONDS


def test_client_request_json_rejects_non_dict_payload_and_list_guards_dir_cycles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        client,
        "_http_request",
        lambda *a, **kw: _FakeResp(200, json_value=["unexpected-list"]),
    )
    with pytest.raises(RemoteError, match="unexpected JSON payload type"):
        client.request_json("POST", "https://example.invalid/api", "tok")

    # Directory cycle protection: API returns a dir entry pointing back to itself
    def cyclic_get_contents(
        repo_id: str, path: str, token: str, *, branch: str = "master", base_url: str | None = None
    ) -> list[dict[str, Any]]:
        if not path:
            return [
                {"type": "dir", "path": "loop"},
                {"type": "file", "path": "ok.jsonl", "sha": "a" * 40},
            ]
        return [{"type": "dir", "path": "loop"}]

    monkeypatch.setattr(client, "get_contents", cyclic_get_contents)
    entries = client.list_repo_file_entries("Owner/repo", "tok")
    assert entries == [{"path": "ok.jsonl", "sha": "a" * 40}]


def test_lfs_bom_pointer_and_conflict_aware_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bom_pointer = "\ufeffversion https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 10\n"
    assert lfs.is_lfs_pointer(bom_pointer)

    original = b"*.jsonl filter=lfs\n"
    concurrent_other = b"*.jsonl filter=lfs\n*.bin filter=lfs\n"
    manifest_file = tmp_path / "lfs-manifest.json"
    _path, digest = manifest.write_lfs_rule_manifest(
        manifest_file,
        "Owner/repo",
        "sha-orig",
        {".jsonl"},
        ["*.jsonl filter=lfs"],
        b"",
    )

    # Case 1: PUT fails with HTTP 409 conflict -> rollback MUST be skipped to preserve concurrent commit
    restore_calls: list[bytes] = []
    monkeypatch.setattr(
        lfs,
        "_get_gitattributes",
        lambda *a, **kw: {
            "sha": "sha-orig",
            "content": base64.b64encode(original).decode("ascii"),
        },
    )

    def raise_409(*_a: Any, **_kw: Any) -> None:
        raise RemoteError("PUT .gitattributes failed: HTTP 409: conflict")

    monkeypatch.setattr(lfs, "_write_gitattributes", raise_409)
    monkeypatch.setattr(
        lfs,
        "_restore_gitattributes",
        lambda _r, _t, orig, **kw: restore_calls.append(orig),
    )
    with pytest.raises(RemoteError, match="HTTP 409"):
        lfs.remove_lfs_rules(
            "Owner/repo",
            "tok",
            {".jsonl"},
            manifest_path=manifest_file,
            manifest_sha256=digest,
            confirm=True,
            expected_gitattributes_sha="sha-orig",
        )
    assert restore_calls == []

    # Case 2: PUT fails with HTTP 502 (ambiguous/partial write) -> rollback IS triggered
    def raise_502(*_a: Any, **_kw: Any) -> None:
        raise RemoteError("PUT .gitattributes failed: HTTP 502: bad gateway")

    monkeypatch.setattr(lfs, "_write_gitattributes", raise_502)
    with pytest.raises(RemoteError, match="HTTP 502"):
        lfs.remove_lfs_rules(
            "Owner/repo",
            "tok",
            {".jsonl"},
            manifest_path=manifest_file,
            manifest_sha256=digest,
            confirm=True,
            expected_gitattributes_sha="sha-orig",
        )
    assert restore_calls == [original]
    assert concurrent_other != original


def test_manifest_rejects_symlinks_and_oversized_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_manifest = tmp_path / "real.json"
    _path, digest = manifest.write_prefix_manifest(
        real_manifest, "Owner/repo", "data/", [{"path": "data/a.jsonl", "sha": "a" * 40}]
    )

    link_path = tmp_path / "link.json"
    try:
        os.symlink(real_manifest, link_path)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable on this platform")

    with pytest.raises(ManifestAuthError, match="symbolic link"):
        manifest.load_prefix_manifest(link_path, "Owner/repo", "data/", digest)
    with pytest.raises(ManifestAuthError, match="symbolic link"):
        manifest.write_prefix_manifest(link_path, "Owner/repo", "data/", [])

    # Oversized manifest DoS cap
    monkeypatch.setattr(manifest, "MAX_MANIFEST_BYTES", 16)
    with pytest.raises(ManifestAuthError, match="exceeds maximum allowed size"):
        manifest.load_prefix_manifest(real_manifest, "Owner/repo", "data/", digest)
