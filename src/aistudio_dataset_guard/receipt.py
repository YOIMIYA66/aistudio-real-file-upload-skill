"""Cryptographic dataset lockfiles, verifiable upload receipts, and resume state."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from . import __version__, client, paths
from .exceptions import ManifestAuthError, UsageError, die

LOCKFILE_SCHEMA = 1
STATE_SCHEMA = 1
DEFAULT_STATE_FILENAME = ".aistudio-guard-state.json"


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    """Write ``data`` to ``target`` via same-directory temp file + ``os.replace``."""

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(data)
            handle.flush()
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def sha256_bytes(data: bytes) -> str:
    """Return lowercase hex SHA-256 digest of ``data``."""

    return hashlib.sha256(data).hexdigest()


def sha256_file(file_path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    """Stream-hash ``file_path`` with SHA-256 in O(1) memory."""

    hasher = hashlib.sha256()
    with file_path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def dual_hash_file(
    file_path: Path, *, chunk_size: int = 1024 * 1024
) -> tuple[int, str, str]:
    """Compute ``(size, sha256_hex, git_blob_sha1_hex)`` in a single O(1)-memory pass."""

    size = file_path.stat().st_size
    sha256_h = hashlib.sha256()
    git_h = hashlib.sha1()
    git_h.update(f"blob {size}\0".encode("ascii"))
    read_total = 0
    with file_path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            read_total += len(chunk)
            sha256_h.update(chunk)
            git_h.update(chunk)
    if read_total != size:
        # Rare concurrent resize fallback: recompute exact Git blob header from actual bytes
        return (
            read_total,
            sha256_h.hexdigest(),
            client.git_blob_sha_file(file_path, chunk_size=chunk_size),
        )
    return size, sha256_h.hexdigest(), git_h.hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return sha256_bytes(data)


def build_receipt(
    files: list[tuple[Path, str]],
    *,
    repo_id: str | None = None,
    branch: str = "master",
    tool_version: str | None = None,
    statuses: dict[str, str] | None = None,
    workers: int = 1,
) -> dict[str, Any]:
    """Build a deterministic cryptographic receipt/lockfile using O(1)-memory streaming hashing."""

    ordered = sorted(files, key=lambda item: item[1])

    def _hash_entry(item: tuple[Path, str]) -> dict[str, Any]:
        local_path, repo_path = item
        size, digest_sha256, git_sha = dual_hash_file(local_path)
        entry: dict[str, Any] = {
            "path": repo_path,
            "size": size,
            "sha256": digest_sha256,
            "gitBlobSha": git_sha,
        }
        if statuses and repo_path in statuses:
            entry["status"] = statuses[repo_path]
        return entry

    if workers > 1 and len(ordered) > 1:
        with ThreadPoolExecutor(max_workers=min(workers, len(ordered))) as pool:
            entries = list(pool.map(_hash_entry, ordered))
    else:
        entries = [_hash_entry(item) for item in ordered]
    total_bytes = sum(int(entry["size"]) for entry in entries)

    payload: dict[str, Any] = {
        "schemaVersion": LOCKFILE_SCHEMA,
        "tool": "aistudio-dataset-guard",
        "toolVersion": tool_version or __version__,
        "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "repoId": paths.normalize_repo_id(repo_id) if repo_id else None,
        "branch": branch,
        "fileCount": len(entries),
        "totalBytes": total_bytes,
        "files": entries,
    }
    return payload


def write_receipt(
    output_path: Path, receipt: dict[str, Any], *, force: bool = True
) -> tuple[Path, str]:
    """Atomically write receipt JSON to ``output_path`` and return ``(resolved_path, sha256_digest)``."""

    if output_path.is_symlink():
        die(f"Refusing to write lockfile through symbolic link: {output_path}", error=ManifestAuthError)
    resolved = output_path.resolve()
    if not resolved.parent.is_dir():
        die(f"Receipt parent directory not found: {resolved.parent}", error=UsageError)
    if resolved.exists() and not force:
        die(
            f"Refusing to overwrite existing lockfile: {resolved}. Pass --force to replace it.",
            error=UsageError,
        )
    raw = (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _atomic_write_bytes(resolved, raw)
    return resolved, sha256_bytes(raw)


def load_receipt(lock_path: Path) -> dict[str, Any]:
    """Load and validate a lockfile/receipt JSON document."""

    if lock_path.is_symlink():
        die(f"Refusing to read lockfile from symbolic link: {lock_path}", error=ManifestAuthError)
    resolved = lock_path.resolve()
    if not resolved.is_file():
        die(f"Lockfile not found: {resolved}", error=UsageError)
    try:
        payload = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        die(f"Unable to parse lockfile {resolved}: {exc}", error=ManifestAuthError)
    if (
        not isinstance(payload, dict)
        or payload.get("schemaVersion") != LOCKFILE_SCHEMA
        or not isinstance(payload.get("files"), list)
    ):
        die(f"Unsupported or malformed lockfile: {resolved}", error=ManifestAuthError)
    return payload


def verify_against_lock(
    files: list[tuple[Path, str]],
    lock_payload: dict[str, Any],
    *,
    lock_file_path: Path | None = None,
) -> list[dict[str, str]]:
    """Compare local ``files`` against ``lock_payload`` and return a list of drift dicts."""

    expected: dict[str, dict[str, Any]] = {
        entry["path"]: entry
        for entry in lock_payload["files"]
        if isinstance(entry, dict) and "path" in entry
    }
    resolved_lock = lock_file_path.resolve() if lock_file_path is not None else None
    actual_map = {
        repo_path: local_path
        for local_path, repo_path in files
        if resolved_lock is None or local_path.resolve() != resolved_lock
    }
    drifts: list[dict[str, str]] = []

    for repo_path in sorted(expected):
        entry = expected[repo_path]
        if repo_path not in actual_map:
            drifts.append({"path": repo_path, "kind": "missing", "detail": "file missing locally"})
            continue
        local_path = actual_map[repo_path]
        actual_size = local_path.stat().st_size
        expected_size = entry.get("size")
        if expected_size is not None and actual_size != int(expected_size):
            drifts.append(
                {
                    "path": repo_path,
                    "kind": "modified",
                    "detail": f"size expected={expected_size} actual={actual_size}",
                }
            )
            continue
        actual_sha = sha256_file(local_path)
        if actual_sha != entry.get("sha256"):
            drifts.append(
                {
                    "path": repo_path,
                    "kind": "modified",
                    "detail": f"sha256 expected={entry.get('sha256')} actual={actual_sha}",
                }
            )

    for repo_path in sorted(actual_map):
        if repo_path not in expected:
            drifts.append({"path": repo_path, "kind": "extra", "detail": "untracked local file"})

    return drifts


def verify_remote_against_lock(
    repo_id: str,
    token: str,
    lock_payload: dict[str, Any],
    *,
    branch: str = "master",
) -> list[dict[str, str]]:
    """Compare remote repository Git blob SHAs against ``lock_payload`` without downloading files."""

    from . import config

    normalized_repo = paths.normalize_repo_id(repo_id)
    remote_entries = (
        client.list_repo_file_entries(normalized_repo, token)
        if branch == config.DEFAULT_BRANCH
        else client.list_repo_file_entries(normalized_repo, token, branch=branch)
    )
    remote_map = {entry["path"]: entry["sha"] for entry in remote_entries}
    expected: dict[str, dict[str, Any]] = {
        entry["path"]: entry
        for entry in lock_payload["files"]
        if isinstance(entry, dict) and "path" in entry
    }
    drifts: list[dict[str, str]] = []

    for repo_path in sorted(expected):
        entry = expected[repo_path]
        if repo_path not in remote_map:
            drifts.append(
                {"path": repo_path, "kind": "missing_remote", "detail": "file missing on remote"}
            )
            continue
        actual_blob_sha = remote_map[repo_path]
        if actual_blob_sha != entry.get("gitBlobSha"):
            drifts.append(
                {
                    "path": repo_path,
                    "kind": "modified_remote",
                    "detail": f"gitBlobSha expected={entry.get('gitBlobSha')} actual={actual_blob_sha}",
                }
            )

    for repo_path in sorted(remote_map):
        if repo_path not in expected and repo_path != ".gitattributes":
            drifts.append(
                {
                    "path": repo_path,
                    "kind": "extra_remote",
                    "detail": f"untracked remote file (sha={remote_map[repo_path]})",
                }
            )
    return drifts


def load_upload_state(
    state_path: Path, *, repo_id: str, branch: str
) -> dict[str, Any]:
    """Load an existing upload resume state file, or initialize an empty one."""

    if state_path.is_symlink():
        die(f"Refusing to read upload state from symbolic link: {state_path}", error=ManifestAuthError)
    normalized_repo = paths.normalize_repo_id(repo_id)
    base: dict[str, Any] = {
        "schemaVersion": STATE_SCHEMA,
        "repoId": normalized_repo,
        "branch": branch,
        "updatedAt": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "completed": {},
        "failed": {},
    }
    resolved = state_path.resolve()
    if not resolved.exists():
        return base
    try:
        loaded = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        die(f"Unable to parse upload state file {resolved}: {exc}", error=ManifestAuthError)
    if (
        not isinstance(loaded, dict)
        or loaded.get("schemaVersion") != STATE_SCHEMA
        or not isinstance(loaded.get("completed"), dict)
        or not isinstance(loaded.get("failed"), dict)
    ):
        die(f"Unsupported or malformed upload state file: {resolved}", error=ManifestAuthError)
    if loaded.get("repoId") != normalized_repo or loaded.get("branch") != branch:
        die(
            f"Upload state file {resolved} targets {loaded.get('repoId')}@{loaded.get('branch')}, "
            f"not {normalized_repo}@{branch}.",
            error=ManifestAuthError,
        )
    return loaded


def save_upload_state(state_path: Path, state: dict[str, Any]) -> Path:
    """Atomically persist upload resume state JSON to ``state_path``."""

    if state_path.is_symlink():
        die(f"Refusing to write upload state through symbolic link: {state_path}", error=ManifestAuthError)
    resolved = state_path.resolve()
    if not resolved.parent.is_dir():
        die(f"State file parent directory not found: {resolved.parent}", error=UsageError)
    state["updatedAt"] = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    raw = (json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _atomic_write_bytes(resolved, raw)
    return resolved


def is_completed_in_state(state: dict[str, Any], repo_path: str, local_sha256: str) -> bool:
    """Return True if ``repo_path`` was already uploaded with the exact ``local_sha256``."""

    completed = state.get("completed")
    if not isinstance(completed, dict):
        return False
    entry = completed.get(repo_path)
    return isinstance(entry, dict) and entry.get("sha256") == local_sha256
