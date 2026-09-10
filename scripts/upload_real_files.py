#!/usr/bin/env python3
"""Upload real files to an AI Studio dataset Git repository.

The script writes files through the Git contents API so JSONL/JSON/CSV training
data is stored as real content rather than Git LFS pointer text.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

try:
    import requests
except ImportError:
    print("Missing dependency: requests. Install with: pip install requests", file=sys.stderr)
    raise


GIT_BASE_URL = "https://git.aistudio.baidu.com"
TOKEN_ENV = "AISTUDIO_ACCESS_TOKEN"
DEFAULT_LFS_EXTENSIONS = {".jsonl", ".json", ".csv"}
BACKSLASH_MANIFEST_SCHEMA = 1
PREFIX_MANIFEST_SCHEMA = 1
LFS_RULE_MANIFEST_SCHEMA = 2
REPO_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")
DRIVE_PATH_PATTERN = re.compile(r"^[A-Za-z]:[\\/]")
UTF8_BOM = b"\xef\xbb\xbf"


def die(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def token_from_env() -> str:
    token = os.environ.get(TOKEN_ENV, "").strip()
    if not token:
        die(f"Set {TOKEN_ENV} in the current shell first.")
    return token


def _contains_control_characters(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)


def normalize_repo_id(repo_id: str) -> str:
    repo = repo_id.strip()
    if not repo or _contains_control_characters(repo):
        die("--repo-id contains invalid control characters or is empty.")
    if "\\" in repo or not REPO_ID_PATTERN.fullmatch(repo):
        die("--repo-id must be exactly owner/repository using letters, digits, dot, underscore or hyphen.")
    owner, name = repo.split("/", 1)
    if owner in {".", ".."} or name in {".", ".."}:
        die("--repo-id cannot contain dot-path traversal segments.")
    return repo


def _validate_repo_path_text(path: str, *, exact: bool, allow_trailing_separator: bool = False) -> str:
    if not isinstance(path, str):
        die("Repository path must be text.")
    if _contains_control_characters(path):
        die("Repository path contains control characters.")
    if path.startswith(("/", "\\")) or DRIVE_PATH_PATTERN.match(path) or path.startswith("//") or path.startswith("\\\\"):
        die(f"Repository path must be relative: {path!r}")

    candidate = path if exact else path.replace("\\", "/")
    segment_view = candidate.replace("\\", "/")
    if segment_view.endswith("/"):
        if exact or not allow_trailing_separator:
            label = "Exact repository path" if exact else "Repository file path"
            die(f"{label} cannot end with a path separator: {path!r}")
        segment_view = segment_view.rstrip("/")
        candidate = candidate.rstrip("/\\")
    if not segment_view:
        return ""
    segments = segment_view.split("/")
    if any(segment in {"", ".", ".."} for segment in segments):
        die(f"Repository path contains an unsafe or empty segment: {path!r}")
    return candidate


def normalize_repo_path(path: str) -> str:
    """Normalize a repository file path without changing file identity."""
    return _validate_repo_path_text(path, exact=False)


def normalize_repo_prefix(path: str) -> str:
    """Normalize a directory/prefix selector; one trailing separator is semantic sugar."""
    return _validate_repo_path_text(path, exact=False, allow_trailing_separator=True)


def validate_exact_repo_path(path: str) -> str:
    return _validate_repo_path_text(path, exact=True)


def api_url(repo_id: str, path: str) -> str:
    repo = quote(normalize_repo_id(repo_id), safe="/")
    repo_path = quote(normalize_repo_path(path), safe="/")
    return f"{GIT_BASE_URL}/api/v1/repos/{repo}/contents/{repo_path}"


def exact_api_url(repo_id: str, path: str) -> str:
    """Build a URL preserving literal backslashes after strict traversal checks."""
    repo = quote(normalize_repo_id(repo_id), safe="/")
    repo_path = quote(validate_exact_repo_path(path), safe="/")
    return f"{GIT_BASE_URL}/api/v1/repos/{repo}/contents/{repo_path}"


def request_json(method: str, url: str, token: str, **kwargs: Any) -> dict[str, Any]:
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"token {token}"
    resp = requests.request(method, url, headers=headers, timeout=180, **kwargs)
    if resp.status_code >= 400:
        die(f"{method} {url} failed: HTTP {resp.status_code}: {resp.text[:500]}")
    return resp.json()


def get_contents(repo_id: str, path: str, token: str) -> dict[str, Any] | list[dict[str, Any]] | None:
    url = api_url(repo_id, path)
    resp = requests.get(url, headers={"Authorization": f"token {token}"}, params={"ref": "master"}, timeout=60)
    if resp.status_code == 404:
        return None
    if resp.status_code >= 400:
        die(f"GET {path} failed: HTTP {resp.status_code}: {resp.text[:500]}")
    return resp.json()


def get_exact_contents(repo_id: str, path: str, token: str) -> dict[str, Any] | None:
    url = exact_api_url(repo_id, path)
    resp = requests.get(url, headers={"Authorization": f"token {token}"}, params={"ref": "master"}, timeout=60)
    if resp.status_code == 404:
        return None
    if resp.status_code >= 400:
        die(f"GET exact path {path} failed: HTTP {resp.status_code}: {resp.text[:500]}")
    return resp.json()


def list_repo_files(repo_id: str, token: str, path: str = "") -> list[str]:
    return [entry["path"] for entry in list_repo_file_entries(repo_id, token, path)]


def list_repo_file_entries(repo_id: str, token: str, path: str = "") -> list[dict[str, str]]:
    info = get_contents(repo_id, path, token)
    if not info:
        return []
    items = info if isinstance(info, list) else [info]
    result: list[dict[str, str]] = []
    for item in items:
        item_path = normalize_repo_path(item.get("path") or item.get("name") or "")
        if not item_path:
            continue
        if item.get("type") == "dir":
            result.extend(list_repo_file_entries(repo_id, token, item_path))
            continue
        sha = item.get("sha")
        if not isinstance(sha, str) or not sha.strip():
            die(f"Remote path has no stable SHA: {item_path}")
        result.append({"path": item_path, "sha": sha})
    return result


def decode_inline_bytes(info: dict[str, Any] | None) -> bytes:
    if not info:
        return b""
    raw = (info.get("content") or "").strip()
    if not raw:
        return b""
    try:
        return base64.b64decode(raw)
    except Exception as exc:
        die(f"Unable to decode remote inline content: {exc}")


def decode_inline_content(info: dict[str, Any] | None) -> str:
    if not info:
        return ""
    try:
        return decode_inline_bytes(info).decode("utf-8", errors="replace")
    except Exception:
        return ""


def decode_inline_utf8_strict(info: dict[str, Any] | None, label: str) -> tuple[bytes, str, bytes]:
    raw_bytes = decode_inline_bytes(info)
    bom = UTF8_BOM if raw_bytes.startswith(UTF8_BOM) else b""
    body_bytes = raw_bytes[len(bom):]
    try:
        return raw_bytes, body_bytes.decode("utf-8"), bom
    except UnicodeDecodeError as exc:
        die(f"{label} is not valid UTF-8 and cannot be rewritten safely: {exc}")


def is_lfs_pointer(text: str) -> bool:
    return text.startswith("version https://git-lfs.github.com/spec/v1") and "\noid sha256:" in text


def preflight_upload_targets(
    repo_id: str,
    token: str,
    files: list[tuple[Path, str]],
    overwrite_existing: bool,
    expected_remote_sha: str | None = None,
) -> dict[str, str | None]:
    normalize_repo_id(repo_id)
    authorized: dict[str, str | None] = {}
    for _local_path, raw_repo_path in files:
        repo_path = normalize_repo_path(raw_repo_path)
        if not repo_path:
            die("Upload target path cannot be empty.")
        if repo_path.rsplit("/", 1)[-1] == ".gitattributes":
            die(
                f"Repository configuration is not an ordinary upload target: {repo_path}. "
                "Exclude it from the upload set and use a separately approved configuration change; "
                "LFS-rule removal has its own manifest authorization flow."
            )
        current = get_contents(repo_id, repo_path, token)
        if isinstance(current, list):
            die(f"Remote upload target is a directory, not a file: {repo_path}")
        if current is None:
            if expected_remote_sha is not None:
                die(f"Expected remote SHA {expected_remote_sha} but target does not exist: {repo_path}")
            authorized[repo_path] = None
            continue

        current_sha = current.get("sha")
        if not isinstance(current_sha, str) or not current_sha.strip():
            die(f"Remote upload target has no stable SHA: {repo_path}")
        if not overwrite_existing:
            die(
                f"Remote upload target already exists: {repo_path} (sha={current_sha}). "
                "Re-run with --overwrite-existing only when replacing that remote file is explicitly intended."
            )
        if expected_remote_sha is not None and current_sha != expected_remote_sha:
            die(f"Remote upload target changed: {repo_path} (expected {expected_remote_sha}, found {current_sha}).")
        authorized[repo_path] = current_sha
        print(f"OVERWRITE_TARGET\t{repo_path}\tsha={current_sha}")
    return authorized


def write_file(repo_id: str, path: str, data: bytes, token: str, message: str, authorized_remote_sha: str | None = None) -> None:
    payload: dict[str, Any] = {
        "branch": "master",
        "message": message,
        "content": base64.b64encode(data).decode("ascii"),
    }
    method = "POST"
    if authorized_remote_sha is not None:
        payload["sha"] = authorized_remote_sha
        method = "PUT"
    request_json(method, api_url(repo_id, path), token, json=payload)


def delete_file_at_sha(repo_id: str, path: str, sha: str, token: str, message: str) -> None:
    request_json("DELETE", api_url(repo_id, path), token, json={"branch": "master", "message": message, "sha": sha})


def delete_exact_file_at_sha(repo_id: str, path: str, sha: str, token: str, message: str) -> None:
    request_json("DELETE", exact_api_url(repo_id, path), token, json={"branch": "master", "message": message, "sha": sha})


def remove_lfs_rules(
    repo_id: str,
    token: str,
    extensions: set[str],
    *,
    manifest_path: Path | None = None,
    manifest_sha256: str | None = None,
    confirm: bool = False,
    expected_gitattributes_sha: str | None = None,
    dry_run: bool = False,
) -> list[str]:
    approved_change = None
    if confirm:
        if manifest_path is None or not manifest_sha256:
            die("Confirmed LFS-rule changes require the approved manifest and its SHA-256 digest.")
        approved_change = load_lfs_rule_manifest(manifest_path, repo_id, manifest_sha256)
    if not extensions:
        if approved_change is not None:
            die("The current upload has no LFS extensions and no longer matches the approved manifest.")
        return []
    info = get_contents(repo_id, ".gitattributes", token)
    if not isinstance(info, dict):
        if approved_change is not None:
            die("Remote .gitattributes no longer exists; preview the configuration change again.")
        return []

    _raw_bytes, text, bom = decode_inline_utf8_strict(info, "Remote .gitattributes")
    kept_chunks: list[str] = []
    removed: list[str] = []
    patterns = {f"*{ext} " for ext in extensions}
    for line in text.splitlines(keepends=True):
        line_body = line.rstrip("\r\n")
        if any(line_body.startswith(pattern) and "filter=lfs" in line_body for pattern in patterns):
            removed.append(line_body)
        else:
            kept_chunks.append(line)
    if not removed:
        if approved_change is not None:
            die("The current LFS-rule selection no longer matches the approved manifest.")
        return []

    replacement_bytes = bom + "".join(kept_chunks).encode("utf-8")
    current_sha = info.get("sha")
    if not isinstance(current_sha, str) or not current_sha.strip():
        die("Remote .gitattributes has no stable SHA.")
    print(f"GITATTRIBUTES_CHANGE\t.gitattributes\tsha={current_sha}")
    for line in removed:
        print(f"  REMOVE_LFS_RULE\t{line}")

    if not confirm:
        if manifest_path is None:
            die("LFS-rule preview requires --lfs-rule-manifest with a new unique path.")
        resolved_manifest, manifest_digest = write_lfs_rule_manifest(
            manifest_path,
            repo_id,
            current_sha,
            extensions,
            removed,
            replacement_bytes,
        )
        print(f"LFS_RULE_MANIFEST\t{resolved_manifest}")
        print(f"LFS_RULE_MANIFEST_SHA256\t{manifest_digest}")
        die(
            "Matching LFS rules require an explicit repository-config write. "
            "Authorize the displayed rules, SHA and manifest digest, then re-run with "
            "--confirm-lfs-rule-change and the approved manifest values."
        )
    if expected_gitattributes_sha != current_sha:
        die(
            f"Remote .gitattributes changed since approval: expected {expected_gitattributes_sha!r}, "
            f"found {current_sha!r}. Preview and authorize the current rules again."
        )

    expected_replacement_digest = hashlib.sha256(replacement_bytes).hexdigest()
    if (
        approved_change["gitattributesSha"] != current_sha
        or approved_change["extensions"] != sorted(extensions)
        or approved_change["removedRules"] != removed
        or approved_change["replacementContentSha256"] != expected_replacement_digest
    ):
        die("The current LFS-rule change differs from the approved manifest. Preview and authorize it again.")

    if dry_run:
        return removed

    payload = {
        "branch": "master",
        "message": "chore: store dataset text files as plain files",
        "sha": current_sha,
        "content": base64.b64encode(replacement_bytes).decode("ascii"),
    }
    request_json("PUT", api_url(repo_id, ".gitattributes"), token, json=payload)
    return removed


def _is_link_or_reparse(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
        attributes = getattr(path.lstat(), "st_file_attributes", 0)
    except OSError as exc:
        die(f"Unable to inspect local upload source {path}: {exc}")
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _resolved_local_path(path: Path) -> Path:
    lexical = path.expanduser()
    if not lexical.is_absolute():
        lexical = Path.cwd() / lexical
    if _is_link_or_reparse(lexical):
        die(f"Local upload source cannot be a symbolic link, junction, or reparse point: {lexical}")
    try:
        return lexical.resolve(strict=True)
    except OSError as exc:
        die(f"Local upload source not found or cannot be resolved safely: {lexical}: {exc}")


def _assert_within_local_root(root: Path, candidate: Path) -> None:
    try:
        common = os.path.commonpath([os.path.normcase(str(root)), os.path.normcase(str(candidate))])
    except ValueError:
        die(f"Local upload source escapes the selected directory: {candidate}")
    if os.path.normcase(common) != os.path.normcase(str(root)):
        die(f"Local upload source escapes the selected directory: {candidate}")


_ConcretePathType = type(Path())
_BOUND_LOCAL_IDENTITIES: dict[str, tuple[int, int, int, int, int]] = {}
_BOUND_LOCAL_ROOTS: dict[str, Path | None] = {}


def _bound_path_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _local_file_identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    # Windows stat and fstat can expose different ctime semantics on newer
    # Python versions. Compare their explicit creation time when available.
    identity_time_ns = (
        info.st_birthtime_ns
        if os.name == "nt" and hasattr(info, "st_birthtime_ns")
        else getattr(info, "st_ctime_ns", int(info.st_ctime * 1_000_000_000))
    )
    return (
        int(info.st_dev),
        int(info.st_ino),
        int(info.st_size),
        int(getattr(info, "st_mtime_ns", int(info.st_mtime * 1_000_000_000))),
        int(identity_time_ns),
    )


def _read_bound_local_upload_bytes(path: Path) -> bytes:
    key = _bound_path_key(path)
    expected_identity = _BOUND_LOCAL_IDENTITIES.get(key)
    if expected_identity is None:
        die(f"Local upload source was not bound before remote preflight: {path}")
    root = _BOUND_LOCAL_ROOTS.get(key)

    try:
        if _is_link_or_reparse(path):
            die(f"Local upload source changed into a link or reparse point after validation: {path}")
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or _local_file_identity(before) != expected_identity:
            die(f"Local upload source changed after validation: {path}")

        with path.open("rb") as source:
            opened = os.fstat(source.fileno())
            current = path.lstat()
            if (
                not stat.S_ISREG(opened.st_mode)
                or not stat.S_ISREG(current.st_mode)
                or _local_file_identity(opened) != expected_identity
                or _local_file_identity(current) != expected_identity
                or not os.path.samestat(opened, current)
                or _is_link_or_reparse(path)
            ):
                die(f"Local upload source identity changed while opening it: {path}")

            resolved = path.resolve(strict=True)
            if root is not None:
                _assert_within_local_root(root, resolved)

            data = source.read()

            opened_after = os.fstat(source.fileno())
            current_after = path.lstat()
            if (
                _local_file_identity(opened_after) != expected_identity
                or opened_after.st_ctime_ns != opened.st_ctime_ns
                or _local_file_identity(current_after) != expected_identity
                or not os.path.samestat(opened_after, current_after)
                or _is_link_or_reparse(path)
            ):
                die(f"Local upload source changed while it was being read: {path}")
            resolved_after = path.resolve(strict=True)
            if root is not None:
                _assert_within_local_root(root, resolved_after)
            return data
    except SystemExit:
        raise
    except OSError as exc:
        die(f"Unable to read the bound local upload source {path}: {exc}")


class _BoundUploadPath(_ConcretePathType):
    def read_bytes(self) -> bytes:
        return _read_bound_local_upload_bytes(self)


def validate_local_upload_file(path: Path, root: Path | None = None) -> Path:
    resolved = _resolved_local_path(path)
    if not resolved.is_file():
        die(f"File not found: {resolved}")
    if root is not None:
        _assert_within_local_root(root, resolved)
    try:
        info = resolved.lstat()
        resolved_again = resolved.resolve(strict=True)
    except OSError as exc:
        die(f"Unable to bind local upload source identity {resolved}: {exc}")
    if _is_link_or_reparse(resolved) or not stat.S_ISREG(info.st_mode):
        die(f"Local upload source is no longer a regular file: {resolved}")
    if root is not None:
        _assert_within_local_root(root, resolved_again)

    bound = _BoundUploadPath(resolved)
    key = _bound_path_key(bound)
    _BOUND_LOCAL_IDENTITIES[key] = _local_file_identity(info)
    _BOUND_LOCAL_ROOTS[key] = Path(root) if root is not None else None
    return bound


def validate_local_upload_root(path: Path) -> Path:
    resolved = _resolved_local_path(path)
    if not resolved.is_dir():
        die(f"Directory not found: {resolved}")
    return resolved


def iter_files(local_dir: Path) -> list[tuple[Path, str]]:
    root = validate_local_upload_root(local_dir)
    result: list[tuple[Path, str]] = []
    for path in sorted(root.rglob("*")):
        if _is_link_or_reparse(path):
            die(f"Local upload directory contains a symbolic link, junction, or reparse point: {path}")
        if path.is_file():
            safe_path = validate_local_upload_file(path, root)
            rel = normalize_repo_path(path.relative_to(root).as_posix())
            result.append((safe_path, rel))
    return result


def upload_extensions(files: list[tuple[Path, str]], explicit_extensions: str | None) -> set[str]:
    if explicit_extensions is not None:
        return {ext.strip().lower() for ext in explicit_extensions.split(",") if ext.strip()}
    return {
        suffix
        for _local_path, repo_path in files
        if (suffix := Path(normalize_repo_path(repo_path)).suffix.lower()) in DEFAULT_LFS_EXTENSIONS
    }


def verify_file(repo_id: str, local_path: Path, repo_path: str, token: str, expected_size: int | None = None) -> bool:
    info = get_contents(repo_id, repo_path, token)
    if not isinstance(info, dict):
        print(f"BAD\t{repo_path}\tmissing")
        return False
    remote_size = info.get("size")
    local_size = local_path.stat().st_size if expected_size is None else expected_size
    pointer = is_lfs_pointer(decode_inline_content(info))
    is_lfs = info.get("is_lfs")
    ok = remote_size == local_size and is_lfs is False and not pointer
    status = "OK" if ok else "BAD"
    print(f"{status}\t{repo_path}\tlocal={local_size}\tremote={remote_size}\tis_lfs={is_lfs}\tpointer={pointer}")
    return ok


def verify_lfs_rules(repo_id: str, token: str, extensions: set[str]) -> bool:
    if not extensions:
        print("OK\tNo uploaded training-data extensions require LFS rule checks")
        return True
    info = get_contents(repo_id, ".gitattributes", token)
    text = decode_inline_content(info if isinstance(info, dict) else None)
    bad = []
    for line in text.splitlines():
        for ext in extensions:
            if line.startswith(f"*{ext} ") and "filter=lfs" in line:
                bad.append(line)
    if bad:
        print("BAD_LFS_RULES")
        for line in bad:
            print(f"  {line}")
        return False
    print("OK\t.gitattributes has no LFS rules for checked extensions")
    return True


def _write_manifest(manifest_path: Path, payload: dict[str, Any], label: str) -> tuple[Path, str]:
    resolved = manifest_path.resolve()
    if not resolved.parent.is_dir():
        die(f"Manifest parent directory not found: {resolved.parent}")
    if resolved.exists():
        die(f"Refusing to overwrite existing manifest: {resolved}. Choose a new unique path.")
    manifest_bytes = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    try:
        with resolved.open("xb") as manifest_file:
            manifest_file.write(manifest_bytes)
            manifest_file.flush()
            os.fsync(manifest_file.fileno())
    except FileExistsError:
        die(f"Refusing to overwrite existing manifest: {resolved}. Choose a new unique path.")
    except OSError as exc:
        try:
            resolved.unlink(missing_ok=True)
        except OSError:
            pass
        die(f"Unable to write {label} manifest: {exc}")
    return resolved, hashlib.sha256(manifest_bytes).hexdigest()


def _load_manifest_payload(manifest_path: Path, expected_sha256: str, digest_flag: str, label: str) -> dict[str, Any]:
    resolved = manifest_path.resolve()
    if not resolved.is_file():
        die(f"{label} manifest not found: {resolved}")
    normalized_digest = expected_sha256.strip().lower()
    if len(normalized_digest) != 64 or any(character not in "0123456789abcdef" for character in normalized_digest):
        die(f"{digest_flag} must be exactly 64 hexadecimal characters.")
    try:
        manifest_bytes = resolved.read_bytes()
    except OSError as exc:
        die(f"Unable to read {label} manifest: {exc}")
    actual_digest = hashlib.sha256(manifest_bytes).hexdigest()
    if actual_digest != normalized_digest:
        die(f"{label} manifest digest mismatch: expected {normalized_digest}, found {actual_digest}.")
    try:
        payload = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        die(f"Unable to parse {label} manifest: {exc}")
    if not isinstance(payload, dict):
        die(f"Unsupported or malformed {label} manifest.")
    return payload


def _validate_manifest_entries(raw_entries: Any, label: str) -> list[dict[str, str]]:
    if not isinstance(raw_entries, list):
        die(f"{label} manifest entries must be a list.")
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw_entry in raw_entries:
        if not isinstance(raw_entry, dict):
            die(f"{label} manifest contains a malformed entry.")
        path = raw_entry.get("path")
        sha = raw_entry.get("sha")
        if not isinstance(path, str) or not path.strip():
            die(f"{label} manifest contains an invalid path.")
        if not isinstance(sha, str) or not sha.strip():
            die(f"{label} manifest contains an invalid SHA for {path!r}.")
        if path in seen:
            die(f"{label} manifest contains a duplicate path: {path}")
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
        "repoId": normalize_repo_id(repo_id),
        "path": ".gitattributes",
        "gitattributesSha": gitattributes_sha,
        "extensions": sorted(extensions),
        "removedRules": removed_rules,
        "replacementContentSha256": hashlib.sha256(replacement_bytes).hexdigest(),
    }
    return _write_manifest(manifest_path, payload, "LFS-rule change")


def load_lfs_rule_manifest(manifest_path: Path, expected_repo_id: str, expected_sha256: str) -> dict[str, Any]:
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
        die("Unsupported or malformed LFS-rule change manifest.")
    normalized_repo_id = normalize_repo_id(expected_repo_id)
    if payload.get("repoId") != normalized_repo_id:
        die(f"LFS-rule manifest repository mismatch: expected {normalized_repo_id}, found {payload.get('repoId')!r}.")

    remote_sha = payload.get("gitattributesSha")
    extensions = payload.get("extensions")
    removed_rules = payload.get("removedRules")
    replacement_digest = payload.get("replacementContentSha256")
    if not isinstance(remote_sha, str) or not remote_sha.strip():
        die("LFS-rule change manifest has no stable .gitattributes SHA.")
    if (
        not isinstance(extensions, list)
        or any(not isinstance(extension, str) or not extension for extension in extensions)
        or extensions != sorted(set(extensions))
    ):
        die("LFS-rule change manifest contains invalid extensions.")
    if (
        not isinstance(removed_rules, list)
        or not removed_rules
        or any(not isinstance(rule, str) or not rule for rule in removed_rules)
    ):
        die("LFS-rule change manifest contains invalid removed rules.")
    if (
        not isinstance(replacement_digest, str)
        or len(replacement_digest) != 64
        or any(character not in "0123456789abcdef" for character in replacement_digest.lower())
    ):
        die("LFS-rule change manifest contains an invalid replacement digest.")
    return payload


def discover_prefix_paths(repo_id: str, token: str, prefix: str) -> list[dict[str, str]]:
    normalize_repo_id(repo_id)
    normalized = normalize_repo_prefix(prefix)
    if not normalized:
        die("--delete-prefix cannot be empty")
    return list_repo_file_entries(repo_id, token, normalized)


def write_prefix_manifest(manifest_path: Path, repo_id: str, prefix: str, candidates: list[dict[str, str]]) -> tuple[Path, str]:
    normalized_repo_id = normalize_repo_id(repo_id)
    normalized = normalize_repo_prefix(prefix)
    validated_candidates = [{"path": normalize_repo_path(item["path"]), "sha": item["sha"]} for item in candidates]
    payload = {
        "schemaVersion": PREFIX_MANIFEST_SCHEMA,
        "operation": "delete-prefix",
        "repoId": normalized_repo_id,
        "prefix": normalized,
        "entries": validated_candidates,
    }
    return _write_manifest(manifest_path, payload, "Prefix deletion")


def load_prefix_manifest(manifest_path: Path, expected_repo_id: str, expected_prefix: str, expected_sha256: str) -> list[dict[str, str]]:
    payload = _load_manifest_payload(manifest_path, expected_sha256, "--delete-prefix-manifest-sha256", "Prefix deletion")
    if payload.get("schemaVersion") != PREFIX_MANIFEST_SCHEMA or payload.get("operation") != "delete-prefix":
        die("Unsupported or malformed prefix deletion manifest.")
    normalized_repo_id = normalize_repo_id(expected_repo_id)
    if payload.get("repoId") != normalized_repo_id:
        die(f"Prefix manifest repository mismatch: expected {normalized_repo_id}, found {payload.get('repoId')!r}.")
    normalized_prefix = normalize_repo_prefix(expected_prefix)
    if not normalized_prefix:
        die("Prefix deletion target cannot be empty.")
    if payload.get("prefix") != normalized_prefix:
        die(f"Prefix manifest target mismatch: expected {normalized_prefix}, found {payload.get('prefix')!r}.")
    entries = _validate_manifest_entries(payload.get("entries"), "Prefix deletion")
    prefix_root = normalized_prefix.rstrip("/")
    normalized_entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in entries:
        normalized_path = normalize_repo_path(entry["path"])
        if normalized_path != prefix_root and not normalized_path.startswith(prefix_root + "/"):
            die(f"Prefix manifest path escapes authorized prefix {normalized_prefix}: {entry['path']}")
        if normalized_path in seen:
            die(f"Prefix deletion manifest contains a normalized duplicate path: {normalized_path}")
        seen.add(normalized_path)
        normalized_entries.append({"path": normalized_path, "sha": entry["sha"]})
    return normalized_entries


def preview_delete_prefix(repo_id: str, token: str, prefix: str, manifest_path: Path) -> None:
    normalized = normalize_repo_prefix(prefix)
    candidates = discover_prefix_paths(repo_id, token, normalized)
    resolved_manifest, manifest_digest = write_prefix_manifest(manifest_path, repo_id, normalized, candidates)
    print(f"DELETE_PREFIX\t{normalized}\t{len(candidates)} file(s)")
    for candidate in candidates:
        print(f"  {candidate['path']}\tsha={candidate['sha']}")
    print(f"PREFIX_MANIFEST\t{resolved_manifest}")
    print(f"PREFIX_MANIFEST_SHA256\t{manifest_digest}")
    print("PREVIEW\tNo prefix paths deleted. Explicit confirmation of this manifest is required.")


def remaining_authorized_deletions(
    entries: list[dict[str, str]],
    get_current: Callable[[str], dict[str, Any] | list[Any] | None],
) -> list[dict[str, str]]:
    remaining: list[dict[str, str]] = []
    for entry in entries:
        current = get_current(entry["path"])
        if current is None:
            print(f"ALREADY_DELETED\t{entry['path']}")
            continue
        if not isinstance(current, dict):
            die(f"Authorized remote path is no longer a file: {entry['path']}")
        current_sha = current.get("sha")
        if current_sha != entry["sha"]:
            die(f"Authorized remote path changed since preview: {entry['path']} (expected {entry['sha']}, found {current_sha!r}).")
        remaining.append(entry)
    return remaining


def confirm_delete_prefix_manifest(repo_id: str, token: str, prefix: str, manifest_path: Path, manifest_sha256: str, dry_run: bool) -> None:
    normalized = normalize_repo_prefix(prefix)
    entries = load_prefix_manifest(manifest_path, repo_id, normalized, manifest_sha256)
    if not entries:
        print("NO_MATCH\tThe authorized prefix manifest contains no paths.")
        return
    remaining_entries = remaining_authorized_deletions(
        entries,
        lambda path: get_contents(repo_id, path, token),
    )
    if not remaining_entries:
        print("DONE\tAll authorized prefix paths were already deleted.")
        return
    print(f"AUTHORIZED_PREFIX_PATHS\t{len(remaining_entries)} remaining file(s)")
    for entry in remaining_entries:
        print(f"  {entry['path']}\tsha={entry['sha']}")
    if dry_run:
        print("DRY_RUN\tPrefix manifest matches current remote objects; no paths deleted.")
        return
    for entry in remaining_entries:
        delete_file_at_sha(repo_id, entry["path"], entry["sha"], token, f"delete folder prefix {normalized}: {entry['path']}")
        print(f"DELETED\t{entry['path']}")


def discover_backslash_paths(repo_id: str, token: str, local_dir: Path, files: list[tuple[Path, str]]) -> list[dict[str, str]]:
    normalize_repo_id(repo_id)
    candidates: list[dict[str, str]] = []
    seen: set[str] = set()
    for local_path, _repo_path in files:
        mistaken = os.path.relpath(local_path, local_dir)
        if "\\" not in mistaken:
            continue
        mistaken = validate_exact_repo_path(mistaken)
        if mistaken in seen:
            continue
        info = get_exact_contents(repo_id, mistaken, token)
        if not info:
            continue
        sha = info.get("sha")
        if not isinstance(sha, str) or not sha.strip():
            die(f"Exact remote path has no stable SHA: {mistaken}")
        candidates.append({"path": mistaken, "sha": sha})
        seen.add(mistaken)
    return candidates


def write_backslash_manifest(manifest_path: Path, repo_id: str, candidates: list[dict[str, str]]) -> tuple[Path, str]:
    normalized_repo_id = normalize_repo_id(repo_id)
    validated_candidates = [{"path": validate_exact_repo_path(item["path"]), "sha": item["sha"]} for item in candidates]
    payload = {"schemaVersion": BACKSLASH_MANIFEST_SCHEMA, "repoId": normalized_repo_id, "entries": validated_candidates}
    return _write_manifest(manifest_path, payload, "Backslash cleanup")


def load_backslash_manifest(manifest_path: Path, expected_repo_id: str, expected_sha256: str) -> list[dict[str, str]]:
    payload = _load_manifest_payload(manifest_path, expected_sha256, "--backslash-manifest-sha256", "Backslash cleanup")
    if payload.get("schemaVersion") != BACKSLASH_MANIFEST_SCHEMA:
        die("Unsupported or malformed backslash cleanup manifest.")
    normalized_repo_id = normalize_repo_id(expected_repo_id)
    if payload.get("repoId") != normalized_repo_id:
        die(f"Manifest repository mismatch: expected {normalized_repo_id}, found {payload.get('repoId')!r}.")
    entries = _validate_manifest_entries(payload.get("entries"), "Backslash cleanup")
    validated: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in entries:
        exact_path = validate_exact_repo_path(entry["path"])
        if "\\" not in exact_path:
            die("Backslash cleanup manifest contains an invalid exact path.")
        if exact_path in seen:
            die(f"Backslash cleanup manifest contains a duplicate exact path: {exact_path}")
        seen.add(exact_path)
        validated.append({"path": exact_path, "sha": entry["sha"]})
    return validated


def preview_backslash_paths(repo_id: str, token: str, local_dir: Path, files: list[tuple[Path, str]], manifest_path: Path) -> None:
    candidates = discover_backslash_paths(repo_id, token, local_dir, files)
    resolved_manifest, manifest_digest = write_backslash_manifest(manifest_path, repo_id, candidates)
    if not candidates:
        print("NO_MATCH\tNo exact remote backslash paths found.")
        print(f"MANIFEST\t{resolved_manifest}")
        print(f"MANIFEST_SHA256\t{manifest_digest}")
        return
    print(f"BACKSLASH_PATHS\t{len(candidates)} file(s)")
    for candidate in candidates:
        print(f"  {candidate['path']}\tsha={candidate['sha']}")
    print(f"MANIFEST\t{resolved_manifest}")
    print(f"MANIFEST_SHA256\t{manifest_digest}")
    print("PREVIEW\tNo backslash paths deleted. Explicit confirmation of this manifest is required.")


def confirm_backslash_manifest(repo_id: str, token: str, manifest_path: Path, manifest_sha256: str, dry_run: bool) -> None:
    entries = load_backslash_manifest(manifest_path, repo_id, manifest_sha256)
    if not entries:
        print("NO_MATCH\tThe authorized manifest contains no paths.")
        return
    remaining_entries = remaining_authorized_deletions(
        entries,
        lambda path: get_exact_contents(repo_id, path, token),
    )
    if not remaining_entries:
        print("DONE\tAll authorized backslash paths were already deleted.")
        return
    print(f"AUTHORIZED_BACKSLASH_PATHS\t{len(remaining_entries)} remaining file(s)")
    for entry in remaining_entries:
        print(f"  {entry['path']}\tsha={entry['sha']}")
    if dry_run:
        print("DRY_RUN\tManifest matches current remote objects; no paths deleted.")
        return
    for entry in remaining_entries:
        delete_exact_file_at_sha(repo_id, entry["path"], entry["sha"], token, f"remove mistaken backslash path {entry['path']}")
        print(f"DELETED_BACKSLASH_PATH\t{entry['path']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload real files to AI Studio dataset Git repositories.")
    parser.add_argument("--repo-id", required=True, help="AI Studio dataset repo_id, for example Owner/repo_name")
    group = parser.add_mutually_exclusive_group(required=False)
    group.add_argument("--local-dir", help="Local directory to upload recursively")
    group.add_argument("--local-file", help="Single local file to upload")
    parser.add_argument("--path-in-repo", help="Target repo file path for --local-file")
    parser.add_argument("--overwrite-existing", action="store_true", help="Explicitly allow replacing upload targets that already exist")
    parser.add_argument("--expected-remote-sha", help="For --local-file overwrite, require the target to have this exact SHA")
    parser.add_argument("--delete-prefix", help="Delete files under this repository prefix using an authorization manifest")
    parser.add_argument("--confirm-delete", action="store_true", help="Confirm deletion from --delete-prefix-manifest")
    parser.add_argument("--delete-prefix-manifest", help="Manifest written during prefix preview and consumed during confirmation")
    parser.add_argument("--delete-prefix-manifest-sha256", help="SHA-256 digest explicitly approved from prefix preview output")
    parser.add_argument("--dry-run", action="store_true", help="Validate targets and confirmations without writing to the remote repository")
    parser.add_argument(
        "--remove-lfs-rules",
        action="store_true",
        help="Detect LFS rules for uploaded training-data extensions; changing .gitattributes requires explicit confirmation",
    )
    parser.add_argument("--confirm-lfs-rule-change", action="store_true", help="Authorize the displayed .gitattributes LFS-rule removal")
    parser.add_argument("--expected-gitattributes-sha", help="Bind --confirm-lfs-rule-change to the approved .gitattributes SHA")
    parser.add_argument("--lfs-rule-manifest", help="Unique manifest written during LFS-rule preview and consumed during confirmation")
    parser.add_argument("--lfs-rule-manifest-sha256", help="SHA-256 digest explicitly approved from LFS-rule preview output")
    parser.add_argument("--verify", action="store_true", help="Verify remote sizes, is_lfs and pointer content after upload")
    parser.add_argument("--delete-backslash-paths", action="store_true", help="Preview exact mistaken repo paths containing backslashes")
    parser.add_argument("--confirm-delete-backslash-paths", action="store_true", help="Delete only path/SHA pairs in --backslash-manifest; requires --delete-backslash-paths")
    parser.add_argument("--backslash-manifest", help="Manifest written during preview and consumed unchanged during confirmation")
    parser.add_argument("--backslash-manifest-sha256", help="SHA-256 digest explicitly approved from the preview output")
    parser.add_argument("--extensions", default=None, help="Explicit comma-separated LFS extensions; default derives only from files in this upload")
    args = parser.parse_args()

    normalize_repo_id(args.repo_id)
    if args.path_in_repo is not None:
        normalize_repo_path(args.path_in_repo)
    if args.delete_prefix is not None:
        normalize_repo_prefix(args.delete_prefix)

    if args.expected_remote_sha and not args.overwrite_existing:
        die("--expected-remote-sha requires --overwrite-existing.")
    if args.expected_remote_sha and not args.local_file:
        die("--expected-remote-sha is supported only with --local-file.")
    if args.confirm_lfs_rule_change and not args.remove_lfs_rules:
        die("--confirm-lfs-rule-change requires --remove-lfs-rules.")
    if args.expected_gitattributes_sha and not args.confirm_lfs_rule_change:
        die("--expected-gitattributes-sha requires --confirm-lfs-rule-change.")
    if args.confirm_lfs_rule_change and not args.expected_gitattributes_sha:
        die("--confirm-lfs-rule-change requires --expected-gitattributes-sha.")
    if args.remove_lfs_rules and not args.lfs_rule_manifest:
        die("--remove-lfs-rules requires --lfs-rule-manifest.")
    if args.confirm_lfs_rule_change and not args.lfs_rule_manifest_sha256:
        die("--confirm-lfs-rule-change requires --lfs-rule-manifest-sha256.")
    if args.lfs_rule_manifest_sha256 and not args.confirm_lfs_rule_change:
        die("--lfs-rule-manifest-sha256 is valid only with --confirm-lfs-rule-change.")
    if (args.lfs_rule_manifest or args.lfs_rule_manifest_sha256) and not args.remove_lfs_rules:
        die("LFS-rule manifest options require --remove-lfs-rules.")

    if args.confirm_delete and not args.delete_prefix:
        die("--confirm-delete requires --delete-prefix.")
    if args.delete_prefix:
        if not args.delete_prefix_manifest:
            die("--delete-prefix requires --delete-prefix-manifest.")
        if args.confirm_delete and not args.delete_prefix_manifest_sha256:
            die("--confirm-delete requires --delete-prefix-manifest-sha256.")
        if args.delete_prefix_manifest_sha256 and not args.confirm_delete:
            die("--delete-prefix-manifest-sha256 is valid only with --confirm-delete.")
        if (
            args.local_dir
            or args.local_file
            or args.path_in_repo
            or args.remove_lfs_rules
            or args.confirm_lfs_rule_change
            or args.expected_gitattributes_sha
            or args.lfs_rule_manifest
            or args.lfs_rule_manifest_sha256
            or args.verify
            or args.overwrite_existing
            or args.expected_remote_sha
        ):
            die("Prefix deletion is a separate mode; do not combine it with upload options.")
    elif args.delete_prefix_manifest or args.delete_prefix_manifest_sha256:
        die("Prefix manifest options require --delete-prefix.")

    if args.confirm_delete_backslash_paths and not args.delete_backslash_paths:
        die("--confirm-delete-backslash-paths requires --delete-backslash-paths.")
    if args.delete_backslash_paths and not args.backslash_manifest:
        die("--delete-backslash-paths requires --backslash-manifest.")
    if args.confirm_delete_backslash_paths and not args.backslash_manifest_sha256:
        die("--confirm-delete-backslash-paths requires --backslash-manifest-sha256.")
    if args.backslash_manifest_sha256 and not args.confirm_delete_backslash_paths:
        die("--backslash-manifest-sha256 is valid only with --confirm-delete-backslash-paths.")
    if args.delete_backslash_paths and not args.confirm_delete_backslash_paths and not args.local_dir:
        die("Backslash-path preview requires --local-dir.")
    if args.confirm_delete_backslash_paths and (args.local_dir or args.local_file or args.path_in_repo):
        die("Backslash-path confirmation consumes only --backslash-manifest; do not provide local upload inputs.")
    if args.delete_backslash_paths and args.delete_prefix:
        die("Backslash-path cleanup cannot be combined with --delete-prefix.")
    if args.delete_backslash_paths and (
        args.remove_lfs_rules
        or args.confirm_lfs_rule_change
        or args.expected_gitattributes_sha
        or args.lfs_rule_manifest
        or args.lfs_rule_manifest_sha256
        or args.verify
        or args.overwrite_existing
        or args.expected_remote_sha
    ):
        die("Backslash-path cleanup is a separate mode; do not combine it with upload options.")

    # Validate all local source identity before credential access or any request.
    root: Path | None = None
    files: list[tuple[Path, str]] | None = None
    local_inputs_required = not args.delete_prefix and not (
        args.delete_backslash_paths and args.confirm_delete_backslash_paths
    )
    if local_inputs_required:
        if args.local_dir:
            root = validate_local_upload_root(Path(args.local_dir))
            files = iter_files(root)
        elif args.local_file:
            local = validate_local_upload_file(Path(args.local_file))
            target = normalize_repo_path(args.path_in_repo or local.name)
            if not target:
                die("Upload target path cannot be empty.")
            files = [(local, target)]
        else:
            die("Provide --local-dir, --local-file, or --delete-prefix.")

    token = token_from_env()

    if args.delete_prefix:
        manifest_path = Path(args.delete_prefix_manifest)
        if args.confirm_delete:
            confirm_delete_prefix_manifest(args.repo_id, token, args.delete_prefix, manifest_path, args.delete_prefix_manifest_sha256, args.dry_run)
        else:
            preview_delete_prefix(args.repo_id, token, args.delete_prefix, manifest_path)
        return

    if args.delete_backslash_paths and args.confirm_delete_backslash_paths:
        confirm_backslash_manifest(args.repo_id, token, Path(args.backslash_manifest), args.backslash_manifest_sha256, args.dry_run)
        return

    if files is None:
        die("Internal error: local upload inputs were not prepared.")

    if args.delete_backslash_paths:
        if root is None:
            die("Backslash-path preview requires a validated local directory.")
        preview_backslash_paths(args.repo_id, token, root, files, Path(args.backslash_manifest))
        return

    authorized_targets = preflight_upload_targets(
        args.repo_id,
        token,
        files,
        overwrite_existing=args.overwrite_existing,
        expected_remote_sha=args.expected_remote_sha,
    )
    extensions = upload_extensions(files, args.extensions)

    # Freeze the entire bound upload set before any configuration or file write.
    # Spill larger sets to a private temporary file instead of retaining all bytes
    # in memory. Later local saves cannot alter the bytes that were validated.
    upload_sizes: dict[str, int] = {}
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as snapshot:
        if not args.dry_run:
            for local_path, repo_path in files:
                data = local_path.read_bytes()
                snapshot.write(data)
                upload_sizes[repo_path] = len(data)
                del data
            snapshot.seek(0)

        if args.remove_lfs_rules:
            removed = remove_lfs_rules(
                args.repo_id,
                token,
                extensions,
                manifest_path=Path(args.lfs_rule_manifest),
                manifest_sha256=args.lfs_rule_manifest_sha256,
                confirm=args.confirm_lfs_rule_change,
                expected_gitattributes_sha=args.expected_gitattributes_sha,
                dry_run=args.dry_run,
            )
            rule_action = "WOULD_REMOVE_LFS_RULE" if args.dry_run else "REMOVED_LFS_RULE"
            for line in removed:
                print(f"{rule_action}\t{line}")

        if args.dry_run:
            for _local_path, repo_path in files:
                print(f"WOULD_UPLOAD\t{repo_path}")
            return

        for _local_path, repo_path in files:
            data = snapshot.read(upload_sizes[repo_path])
            write_file(
                args.repo_id,
                repo_path,
                data,
                token,
                f"upload real file {repo_path}",
                authorized_remote_sha=authorized_targets[repo_path],
            )
            print(f"UPLOADED\t{repo_path}\t{len(data)} bytes")
            del data

    failures = 0
    if args.verify:
        for local_path, repo_path in files:
            if not verify_file(args.repo_id, local_path, repo_path, token, expected_size=upload_sizes[repo_path]):
                failures += 1
        if not verify_lfs_rules(args.repo_id, token, extensions):
            failures += 1

    if failures:
        die(f"Verification failed for {failures} check(s).")


if __name__ == "__main__":
    main()
