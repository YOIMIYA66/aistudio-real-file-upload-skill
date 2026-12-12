"""Cryptographic dataset lockfiles, verifiable upload receipts, and resume state."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any

from . import __version__, client, paths
from .exceptions import ManifestAuthError, UsageError, die

LOCKFILE_SCHEMA = 1
STATE_SCHEMA = 1
DEFAULT_STATE_FILENAME = ".aistudio-guard-state.json"


def sha256_bytes(data: bytes) -> str:
    """Return lowercase hex SHA-256 digest of ``data``."""

    return hashlib.sha256(data).hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return sha256_bytes(data)


def build_receipt(
    files: list[tuple[Path, str]],
    *,
    repo_id: str | None = None,
    branch: str = "master",
    tool_version: str | None = None,
    statuses: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build a deterministic cryptographic receipt/lockfile for ``files``."""

    entries: list[dict[str, Any]] = []
    total_bytes = 0
    for local_path, repo_path in sorted(files, key=lambda item: item[1]):
        data = local_path.read_bytes()
        size = len(data)
        total_bytes += size
        entry: dict[str, Any] = {
            "path": repo_path,
            "size": size,
            "sha256": sha256_bytes(data),
            "gitBlobSha": client.git_blob_sha(data),
        }
        if statuses and repo_path in statuses:
            entry["status"] = statuses[repo_path]
        entries.append(entry)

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
    """Write receipt JSON to ``output_path`` and return ``(resolved_path, sha256_digest)``."""

    resolved = output_path.resolve()
    if not resolved.parent.is_dir():
        die(f"Receipt parent directory not found: {resolved.parent}", error=UsageError)
    if resolved.exists() and not force:
        die(
            f"Refusing to overwrite existing lockfile: {resolved}. Pass --force to replace it.",
            error=UsageError,
        )
    raw = (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    resolved.write_bytes(raw)
    return resolved, sha256_bytes(raw)


def load_receipt(lock_path: Path) -> dict[str, Any]:
    """Load and validate a lockfile/receipt JSON document."""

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
        data = actual_map[repo_path].read_bytes()
        actual_sha256 = sha256_bytes(data)
        if actual_sha256 != entry.get("sha256"):
            drifts.append(
                {
                    "path": repo_path,
                    "kind": "modified",
                    "detail": f"sha256 expected={entry.get('sha256')} actual={actual_sha256}",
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
    """Persist upload resume state JSON to ``state_path``."""

    resolved = state_path.resolve()
    if not resolved.parent.is_dir():
        die(f"State file parent directory not found: {resolved.parent}", error=UsageError)
    state["updatedAt"] = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    raw = (json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    resolved.write_bytes(raw)
    return resolved


def is_completed_in_state(state: dict[str, Any], repo_path: str, local_sha256: str) -> bool:
    """Return True if ``repo_path`` was already uploaded with the exact ``local_sha256``."""

    completed = state.get("completed")
    if not isinstance(completed, dict):
        return False
    entry = completed.get(repo_path)
    return isinstance(entry, dict) and entry.get("sha256") == local_sha256
