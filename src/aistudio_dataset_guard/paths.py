"""Repository identifier, repository-path validation, and atomic symlink-safe file I/O."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from .exceptions import GuardError, UsageError, die

REPO_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")


DRIVE_PATH_PATTERN = re.compile(r"^[A-Za-z]:[\\/]")


def _contains_control_characters(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)


def normalize_repo_id(repo_id: str) -> str:
    repo = repo_id.strip()
    if not repo or _contains_control_characters(repo):
        die("--repo-id contains invalid control characters or is empty.", error=UsageError)
    if "\\" in repo or not REPO_ID_PATTERN.fullmatch(repo):
        die(
            "--repo-id must be exactly owner/repository using letters, digits, dot, underscore or hyphen.",
            error=UsageError,
        )
    owner, name = repo.split("/", 1)
    if owner in {".", ".."} or name in {".", ".."}:
        die("--repo-id cannot contain dot-path traversal segments.", error=UsageError)
    return repo


def _validate_repo_path_text(
    path: str, *, exact: bool, allow_trailing_separator: bool = False
) -> str:
    if not isinstance(path, str):
        die("Repository path must be text.", error=UsageError)
    if _contains_control_characters(path):
        die("Repository path contains control characters.", error=UsageError)
    if (
        path.startswith(("/", "\\"))
        or DRIVE_PATH_PATTERN.match(path)
        or path.startswith("//")
        or path.startswith("\\\\")
    ):
        die(f"Repository path must be relative: {path!r}", error=UsageError)

    candidate = path if exact else path.replace("\\", "/")
    segment_view = candidate.replace("\\", "/")
    if segment_view.endswith("/"):
        if exact or not allow_trailing_separator:
            label = "Exact repository path" if exact else "Repository file path"
            die(f"{label} cannot end with a path separator: {path!r}", error=UsageError)
        segment_view = segment_view.rstrip("/")
        candidate = candidate.rstrip("/\\")
    if not segment_view:
        return ""
    segments = segment_view.split("/")
    if any(segment in {"", ".", ".."} for segment in segments):
        die(f"Repository path contains an unsafe or empty segment: {path!r}", error=UsageError)
    return candidate


def normalize_repo_path(path: str) -> str:
    """Normalize a repository file path without changing file identity."""
    return _validate_repo_path_text(path, exact=False)


def normalize_repo_prefix(path: str) -> str:
    """Normalize a directory/prefix selector; one trailing separator is semantic sugar."""
    return _validate_repo_path_text(path, exact=False, allow_trailing_separator=True)


def validate_exact_repo_path(path: str) -> str:
    return _validate_repo_path_text(path, exact=True)


def atomic_write_bytes(
    target: Path,
    data: bytes,
    *,
    reject_symlink: bool = True,
    error: type[GuardError] = UsageError,
) -> Path:
    """Write ``data`` to ``target`` atomically via same-directory temp file + ``os.replace``.

    Rejects symbolic links by default to prevent symlink-clobbering attacks.
    """

    if reject_symlink and target.is_symlink():
        die(f"Refusing to write file through symbolic link: {target}", error=error)
    resolved = target.resolve()
    if not resolved.parent.is_dir():
        die(f"Output parent directory not found: {resolved.parent}", error=UsageError)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=resolved.parent,
            prefix=f".{resolved.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(data)
            handle.flush()
        os.replace(tmp_path, resolved)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return resolved
