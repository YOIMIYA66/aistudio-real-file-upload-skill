"""Manifest-authorized remote cleanup: folder prefixes and mistaken backslash paths."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import client, manifest, paths, reporters
from .exceptions import ManifestAuthError, PreflightError, RemoteError, UsageError, die


def discover_prefix_paths(repo_id: str, token: str, prefix: str) -> list[dict[str, str]]:
    paths.normalize_repo_id(repo_id)
    normalized = paths.normalize_repo_prefix(prefix)
    if not normalized:
        die("--delete-prefix cannot be empty", error=UsageError)
    return client.list_repo_file_entries(repo_id, token, normalized)


def preview_delete_prefix(repo_id: str, token: str, prefix: str, manifest_path: Path) -> None:
    normalized = paths.normalize_repo_prefix(prefix)
    candidates = discover_prefix_paths(repo_id, token, normalized)
    resolved_manifest, manifest_digest = manifest.write_prefix_manifest(
        manifest_path, repo_id, normalized, candidates
    )
    reporters.line(f"DELETE_PREFIX\t{normalized}\t{len(candidates)} file(s)")
    for candidate in candidates:
        reporters.line(f"  {candidate['path']}\tsha={candidate['sha']}")
    reporters.line(f"PREFIX_MANIFEST\t{resolved_manifest}")
    reporters.line(f"PREFIX_MANIFEST_SHA256\t{manifest_digest}")
    reporters.line(
        "PREVIEW\tNo prefix paths deleted. Explicit confirmation of this manifest is required."
    )


def remaining_authorized_deletions(
    entries: list[dict[str, str]],
    get_current: Callable[[str], dict[str, Any] | list[Any] | None],
) -> list[dict[str, str]]:
    remaining: list[dict[str, str]] = []
    for entry in entries:
        current = get_current(entry["path"])
        if current is None:
            reporters.line(f"ALREADY_DELETED\t{entry['path']}")
            continue
        if not isinstance(current, dict):
            die(
                f"Authorized remote path is no longer a file: {entry['path']}", error=PreflightError
            )
        current_sha = current.get("sha")
        if current_sha != entry["sha"]:
            die(
                f"Authorized remote path changed since preview: {entry['path']} (expected {entry['sha']}, found {current_sha!r}).",
                error=ManifestAuthError,
            )
        remaining.append(entry)
    return remaining


def confirm_delete_prefix_manifest(
    repo_id: str, token: str, prefix: str, manifest_path: Path, manifest_sha256: str, dry_run: bool
) -> None:
    normalized = paths.normalize_repo_prefix(prefix)
    entries = manifest.load_prefix_manifest(manifest_path, repo_id, normalized, manifest_sha256)
    if not entries:
        reporters.line("NO_MATCH\tThe authorized prefix manifest contains no paths.")
        return
    remaining_entries = remaining_authorized_deletions(
        entries,
        lambda path: client.get_contents(repo_id, path, token),
    )
    if not remaining_entries:
        reporters.line("DONE\tAll authorized prefix paths were already deleted.")
        return
    reporters.line(f"AUTHORIZED_PREFIX_PATHS\t{len(remaining_entries)} remaining file(s)")
    for entry in remaining_entries:
        reporters.line(f"  {entry['path']}\tsha={entry['sha']}")
    if dry_run:
        reporters.line("DRY_RUN\tPrefix manifest matches current remote objects; no paths deleted.")
        return
    for entry in remaining_entries:
        client.delete_file_at_sha(
            repo_id,
            entry["path"],
            entry["sha"],
            token,
            f"delete folder prefix {normalized}: {entry['path']}",
        )
        reporters.line(f"DELETED\t{entry['path']}")


def discover_backslash_paths(
    repo_id: str, token: str, local_dir: Path, files: list[tuple[Path, str]]
) -> list[dict[str, str]]:
    paths.normalize_repo_id(repo_id)
    candidates: list[dict[str, str]] = []
    seen: set[str] = set()
    for local_path, _repo_path in files:
        mistaken = os.path.relpath(local_path, local_dir)
        if "\\" not in mistaken:
            continue
        mistaken = paths.validate_exact_repo_path(mistaken)
        if mistaken in seen:
            continue
        info = client.get_exact_contents(repo_id, mistaken, token)
        if not info:
            continue
        sha = info.get("sha")
        if not isinstance(sha, str) or not sha.strip():
            die(f"Exact remote path has no stable SHA: {mistaken}", error=RemoteError)
        candidates.append({"path": mistaken, "sha": sha})
        seen.add(mistaken)
    return candidates


def preview_backslash_paths(
    repo_id: str, token: str, local_dir: Path, files: list[tuple[Path, str]], manifest_path: Path
) -> None:
    candidates = discover_backslash_paths(repo_id, token, local_dir, files)
    resolved_manifest, manifest_digest = manifest.write_backslash_manifest(
        manifest_path, repo_id, candidates
    )
    if not candidates:
        reporters.line("NO_MATCH\tNo exact remote backslash paths found.")
        reporters.line(f"MANIFEST\t{resolved_manifest}")
        reporters.line(f"MANIFEST_SHA256\t{manifest_digest}")
        return
    reporters.line(f"BACKSLASH_PATHS\t{len(candidates)} file(s)")
    for candidate in candidates:
        reporters.line(f"  {candidate['path']}\tsha={candidate['sha']}")
    reporters.line(f"MANIFEST\t{resolved_manifest}")
    reporters.line(f"MANIFEST_SHA256\t{manifest_digest}")
    reporters.line(
        "PREVIEW\tNo backslash paths deleted. Explicit confirmation of this manifest is required."
    )


def confirm_backslash_manifest(
    repo_id: str, token: str, manifest_path: Path, manifest_sha256: str, dry_run: bool
) -> None:
    entries = manifest.load_backslash_manifest(manifest_path, repo_id, manifest_sha256)
    if not entries:
        reporters.line("NO_MATCH\tThe authorized manifest contains no paths.")
        return
    remaining_entries = remaining_authorized_deletions(
        entries,
        lambda path: client.get_exact_contents(repo_id, path, token),
    )
    if not remaining_entries:
        reporters.line("DONE\tAll authorized backslash paths were already deleted.")
        return
    reporters.line(f"AUTHORIZED_BACKSLASH_PATHS\t{len(remaining_entries)} remaining file(s)")
    for entry in remaining_entries:
        reporters.line(f"  {entry['path']}\tsha={entry['sha']}")
    if dry_run:
        reporters.line("DRY_RUN\tManifest matches current remote objects; no paths deleted.")
        return
    for entry in remaining_entries:
        client.delete_exact_file_at_sha(
            repo_id,
            entry["path"],
            entry["sha"],
            token,
            f"remove mistaken backslash path {entry['path']}",
        )
        reporters.line(f"DELETED_BACKSLASH_PATH\t{entry['path']}")
