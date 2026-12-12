"""Authorization manifests: creation, digest binding and verification."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
from typing import Any

from . import paths
from .exceptions import ManifestAuthError, UsageError, die

BACKSLASH_MANIFEST_SCHEMA = 1


PREFIX_MANIFEST_SCHEMA = 1


LFS_RULE_MANIFEST_SCHEMA = 2


MAX_MANIFEST_BYTES = 16 * 1024 * 1024


def _write_manifest(manifest_path: Path, payload: dict[str, Any], label: str) -> tuple[Path, str]:
    if manifest_path.is_symlink():
        die(
            f"Refusing to write {label} manifest through a symbolic link: {manifest_path}",
            error=ManifestAuthError,
        )
    resolved = manifest_path.resolve()
    if not resolved.parent.is_dir():
        die(f"Manifest parent directory not found: {resolved.parent}", error=UsageError)
    if resolved.exists():
        die(
            f"Refusing to overwrite existing manifest: {resolved}. Choose a new unique path.",
            error=UsageError,
        )
    manifest_bytes = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    try:
        with resolved.open("xb") as manifest_file:
            manifest_file.write(manifest_bytes)
            manifest_file.flush()
            os.fsync(manifest_file.fileno())
    except FileExistsError:
        die(
            f"Refusing to overwrite existing manifest: {resolved}. Choose a new unique path.",
            error=UsageError,
        )
    except OSError as exc:
        try:
            resolved.unlink(missing_ok=True)
        except OSError:
            pass
        die(f"Unable to write {label} manifest: {exc}")
    return resolved, hashlib.sha256(manifest_bytes).hexdigest()


def _load_manifest_payload(
    manifest_path: Path, expected_sha256: str, digest_flag: str, label: str
) -> dict[str, Any]:
    if manifest_path.is_symlink():
        die(
            f"Refusing to load {label} manifest from a symbolic link: {manifest_path}",
            error=ManifestAuthError,
        )
    resolved = manifest_path.resolve()
    if not resolved.is_file():
        die(f"{label} manifest not found: {resolved}", error=UsageError)
    normalized_digest = expected_sha256.strip().lower()
    if len(normalized_digest) != 64 or any(
        character not in "0123456789abcdef" for character in normalized_digest
    ):
        die(f"{digest_flag} must be exactly 64 hexadecimal characters.", error=ManifestAuthError)
    try:
        size = resolved.stat().st_size
        if size > MAX_MANIFEST_BYTES:
            die(
                f"{label} manifest exceeds maximum allowed size ({MAX_MANIFEST_BYTES} bytes).",
                error=ManifestAuthError,
            )
        manifest_bytes = resolved.read_bytes()
    except OSError as exc:
        die(f"Unable to read {label} manifest: {exc}", error=UsageError)
    actual_digest = hashlib.sha256(manifest_bytes).hexdigest()
    if not hmac.compare_digest(actual_digest, normalized_digest):
        die(
            f"{label} manifest digest mismatch: expected {normalized_digest}, found {actual_digest}.",
            error=ManifestAuthError,
        )
    try:
        payload = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        die(f"Unable to parse {label} manifest: {exc}", error=ManifestAuthError)
    if not isinstance(payload, dict):
        die(f"Unsupported or malformed {label} manifest.", error=ManifestAuthError)
    return payload


def _validate_manifest_entries(raw_entries: Any, label: str) -> list[dict[str, str]]:
    if not isinstance(raw_entries, list):
        die(f"{label} manifest entries must be a list.", error=ManifestAuthError)
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw_entry in raw_entries:
        if not isinstance(raw_entry, dict):
            die(f"{label} manifest contains a malformed entry.", error=ManifestAuthError)
        path = raw_entry.get("path")
        sha = raw_entry.get("sha")
        if not isinstance(path, str) or not path.strip():
            die(f"{label} manifest contains an invalid path.", error=ManifestAuthError)
        if not isinstance(sha, str) or not sha.strip():
            die(f"{label} manifest contains an invalid SHA for {path!r}.", error=ManifestAuthError)
        if path in seen:
            die(f"{label} manifest contains a duplicate path: {path}", error=ManifestAuthError)
        entries.append({"path": path, "sha": sha})
        seen.add(path)
    return entries


def write_lfs_rule_manifest(
    manifest_path: Path,
    repo_id: str,
    gitattributes_sha: str,
    extensions: set[str],
    removed_rules: list[str],
    replacement_bytes: bytes,
) -> tuple[Path, str]:
    payload = {
        "schemaVersion": LFS_RULE_MANIFEST_SCHEMA,
        "operation": "remove-lfs-rules",
        "repoId": paths.normalize_repo_id(repo_id),
        "path": ".gitattributes",
        "gitattributesSha": gitattributes_sha,
        "extensions": sorted(extensions),
        "removedRules": removed_rules,
        "replacementContentSha256": hashlib.sha256(replacement_bytes).hexdigest(),
    }
    return _write_manifest(manifest_path, payload, "LFS-rule change")


def load_lfs_rule_manifest(
    manifest_path: Path, expected_repo_id: str, expected_sha256: str
) -> dict[str, Any]:
    payload = _load_manifest_payload(
        manifest_path,
        expected_sha256,
        "--lfs-rule-manifest-sha256",
        "LFS-rule change",
    )
    if (
        payload.get("schemaVersion") != LFS_RULE_MANIFEST_SCHEMA
        or payload.get("operation") != "remove-lfs-rules"
        or payload.get("path") != ".gitattributes"
    ):
        die("Unsupported or malformed LFS-rule change manifest.", error=ManifestAuthError)
    normalized_repo_id = paths.normalize_repo_id(expected_repo_id)
    if payload.get("repoId") != normalized_repo_id:
        die(
            f"LFS-rule manifest repository mismatch: expected {normalized_repo_id}, found {payload.get('repoId')!r}.",
            error=ManifestAuthError,
        )

    remote_sha = payload.get("gitattributesSha")
    extensions = payload.get("extensions")
    removed_rules = payload.get("removedRules")
    replacement_digest = payload.get("replacementContentSha256")
    if not isinstance(remote_sha, str) or not remote_sha.strip():
        die("LFS-rule change manifest has no stable .gitattributes SHA.", error=ManifestAuthError)
    if (
        not isinstance(extensions, list)
        or any(not isinstance(extension, str) or not extension for extension in extensions)
        or extensions != sorted(set(extensions))
    ):
        die("LFS-rule change manifest contains invalid extensions.", error=ManifestAuthError)
    if (
        not isinstance(removed_rules, list)
        or not removed_rules
        or any(not isinstance(rule, str) or not rule for rule in removed_rules)
    ):
        die("LFS-rule change manifest contains invalid removed rules.", error=ManifestAuthError)
    if (
        not isinstance(replacement_digest, str)
        or len(replacement_digest) != 64
        or any(character not in "0123456789abcdef" for character in replacement_digest.lower())
    ):
        die(
            "LFS-rule change manifest contains an invalid replacement digest.",
            error=ManifestAuthError,
        )
    return payload


def write_prefix_manifest(
    manifest_path: Path, repo_id: str, prefix: str, candidates: list[dict[str, str]]
) -> tuple[Path, str]:
    normalized_repo_id = paths.normalize_repo_id(repo_id)
    normalized = paths.normalize_repo_prefix(prefix)
    validated_candidates = [
        {"path": paths.normalize_repo_path(item["path"]), "sha": item["sha"]} for item in candidates
    ]
    payload = {
        "schemaVersion": PREFIX_MANIFEST_SCHEMA,
        "operation": "delete-prefix",
        "repoId": normalized_repo_id,
        "prefix": normalized,
        "entries": validated_candidates,
    }
    return _write_manifest(manifest_path, payload, "Prefix deletion")


def load_prefix_manifest(
    manifest_path: Path, expected_repo_id: str, expected_prefix: str, expected_sha256: str
) -> list[dict[str, str]]:
    payload = _load_manifest_payload(
        manifest_path, expected_sha256, "--delete-prefix-manifest-sha256", "Prefix deletion"
    )
    if (
        payload.get("schemaVersion") != PREFIX_MANIFEST_SCHEMA
        or payload.get("operation") != "delete-prefix"
    ):
        die("Unsupported or malformed prefix deletion manifest.", error=ManifestAuthError)
    normalized_repo_id = paths.normalize_repo_id(expected_repo_id)
    if payload.get("repoId") != normalized_repo_id:
        die(
            f"Prefix manifest repository mismatch: expected {normalized_repo_id}, found {payload.get('repoId')!r}.",
            error=ManifestAuthError,
        )
    normalized_prefix = paths.normalize_repo_prefix(expected_prefix)
    if not normalized_prefix:
        die("Prefix deletion target cannot be empty.", error=UsageError)
    if payload.get("prefix") != normalized_prefix:
        die(
            f"Prefix manifest target mismatch: expected {normalized_prefix}, found {payload.get('prefix')!r}.",
            error=ManifestAuthError,
        )
    entries = _validate_manifest_entries(payload.get("entries"), "Prefix deletion")
    prefix_root = normalized_prefix.rstrip("/")
    normalized_entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in entries:
        normalized_path = paths.normalize_repo_path(entry["path"])
        if normalized_path != prefix_root and not normalized_path.startswith(prefix_root + "/"):
            die(
                f"Prefix manifest path escapes authorized prefix {normalized_prefix}: {entry['path']}",
                error=ManifestAuthError,
            )
        if normalized_path in seen:
            die(
                f"Prefix deletion manifest contains a normalized duplicate path: {normalized_path}",
                error=ManifestAuthError,
            )
        seen.add(normalized_path)
        normalized_entries.append({"path": normalized_path, "sha": entry["sha"]})
    return normalized_entries


def write_backslash_manifest(
    manifest_path: Path, repo_id: str, candidates: list[dict[str, str]]
) -> tuple[Path, str]:
    normalized_repo_id = paths.normalize_repo_id(repo_id)
    validated_candidates = [
        {"path": paths.validate_exact_repo_path(item["path"]), "sha": item["sha"]}
        for item in candidates
    ]
    payload = {
        "schemaVersion": BACKSLASH_MANIFEST_SCHEMA,
        "repoId": normalized_repo_id,
        "entries": validated_candidates,
    }
    return _write_manifest(manifest_path, payload, "Backslash cleanup")


def load_backslash_manifest(
    manifest_path: Path, expected_repo_id: str, expected_sha256: str
) -> list[dict[str, str]]:
    payload = _load_manifest_payload(
        manifest_path, expected_sha256, "--backslash-manifest-sha256", "Backslash cleanup"
    )
    if payload.get("schemaVersion") != BACKSLASH_MANIFEST_SCHEMA:
        die("Unsupported or malformed backslash cleanup manifest.", error=ManifestAuthError)
    normalized_repo_id = paths.normalize_repo_id(expected_repo_id)
    if payload.get("repoId") != normalized_repo_id:
        die(
            f"Manifest repository mismatch: expected {normalized_repo_id}, "
            f"found {payload.get('repoId')!r}.",
            error=ManifestAuthError,
        )
    entries = _validate_manifest_entries(payload.get("entries"), "Backslash cleanup")
    validated: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in entries:
        exact_path = paths.validate_exact_repo_path(entry["path"])
        if "\\" not in exact_path:
            die(
                "Backslash cleanup manifest contains an invalid exact path.",
                error=ManifestAuthError,
            )
        if exact_path in seen:
            die(
                f"Backslash cleanup manifest contains a duplicate exact path: {exact_path}",
                error=ManifestAuthError,
            )
        seen.add(exact_path)
        validated.append({"path": exact_path, "sha": entry["sha"]})
    return validated
