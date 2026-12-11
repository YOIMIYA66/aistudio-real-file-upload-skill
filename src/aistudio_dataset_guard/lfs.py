"""Git LFS pointer detection and controlled .gitattributes rule removal."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path

from . import client, manifest, reporters
from .exceptions import (
    GuardError,
    ManifestAuthError,
    PreflightError,
    RemoteError,
    UsageError,
    die,
)


def is_lfs_pointer(text: str) -> bool:
    return text.startswith("version https://git-lfs.github.com/spec/v1") and "\noid sha256:" in text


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
            die(
                "Confirmed LFS-rule changes require the approved manifest and its SHA-256 digest.",
                error=ManifestAuthError,
            )
        approved_change = manifest.load_lfs_rule_manifest(manifest_path, repo_id, manifest_sha256)
    if not extensions:
        if approved_change is not None:
            die(
                "The current upload has no LFS extensions and no longer matches the approved manifest.",
                error=ManifestAuthError,
            )
        return []
    info = client.get_contents(repo_id, ".gitattributes", token)
    if not isinstance(info, dict):
        if approved_change is not None:
            die(
                "Remote .gitattributes no longer exists; preview the configuration change again.",
                error=ManifestAuthError,
            )
        return []

    _raw_bytes, text, bom = client.decode_inline_utf8_strict(info, "Remote .gitattributes")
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
            die(
                "The current LFS-rule selection no longer matches the approved manifest.",
                error=ManifestAuthError,
            )
        return []

    replacement_bytes = bom + "".join(kept_chunks).encode("utf-8")
    current_sha = info.get("sha")
    if not isinstance(current_sha, str) or not current_sha.strip():
        die("Remote .gitattributes has no stable SHA.", error=RemoteError)
    reporters.line(f"GITATTRIBUTES_CHANGE\t.gitattributes\tsha={current_sha}")
    for line in removed:
        reporters.line(f"  REMOVE_LFS_RULE\t{line}")

    if not confirm:
        if manifest_path is None:
            die(
                "LFS-rule preview requires --lfs-rule-manifest with a new unique path.",
                error=UsageError,
            )
        resolved_manifest, manifest_digest = manifest.write_lfs_rule_manifest(
            manifest_path,
            repo_id,
            current_sha,
            extensions,
            removed,
            replacement_bytes,
        )
        reporters.line(f"LFS_RULE_MANIFEST\t{resolved_manifest}")
        reporters.line(f"LFS_RULE_MANIFEST_SHA256\t{manifest_digest}")
        die(
            "Matching LFS rules require an explicit repository-config write. "
            "Authorize the displayed rules, SHA and manifest digest, then re-run with "
            "--confirm-lfs-rule-change and the approved manifest values.",
            error=PreflightError,
        )
    if expected_gitattributes_sha != current_sha:
        die(
            f"Remote .gitattributes changed since approval: expected {expected_gitattributes_sha!r}, "
            f"found {current_sha!r}. Preview and authorize the current rules again.",
            error=ManifestAuthError,
        )

    expected_replacement_digest = hashlib.sha256(replacement_bytes).hexdigest()
    if (
        approved_change["gitattributesSha"] != current_sha
        or approved_change["extensions"] != sorted(extensions)
        or approved_change["removedRules"] != removed
        or approved_change["replacementContentSha256"] != expected_replacement_digest
    ):
        die(
            "The current LFS-rule change differs from the approved manifest. Preview and authorize it again.",
            error=ManifestAuthError,
        )

    if dry_run:
        return removed

    try:
        _write_gitattributes(
            repo_id,
            token,
            current_sha,
            replacement_bytes,
            "chore: store dataset text files as plain files",
        )
    except BaseException:
        _restore_gitattributes(repo_id, token, _raw_bytes)
        raise
    return removed


def _write_gitattributes(
    repo_id: str,
    token: str,
    sha: str,
    content: bytes,
    message: str,
) -> None:
    """Write one .gitattributes revision bound to an expected remote SHA."""

    payload = {
        "branch": "master",
        "message": message,
        "sha": sha,
        "content": base64.b64encode(content).decode("ascii"),
    }
    client.request_json("PUT", client.api_url(repo_id, ".gitattributes"), token, json=payload)


def _restore_gitattributes(repo_id: str, token: str, original_bytes: bytes) -> None:
    """Best-effort rollback after a failed or partial .gitattributes write."""

    try:
        info = client.get_contents(repo_id, ".gitattributes", token)
        if not isinstance(info, dict):
            return
        sha = info.get("sha")
        if not isinstance(sha, str) or not sha.strip():
            return
        if client.decode_inline_bytes(info) == original_bytes:
            return
        _write_gitattributes(
            repo_id,
            token,
            sha,
            original_bytes,
            "chore: restore .gitattributes after a failed LFS-rule change",
        )
        reporters.line("RESTORED_GITATTRIBUTES\t.gitattributes")
    except GuardError:
        reporters.note(
            "Rollback failed: restore .gitattributes manually from the previewed manifest."
        )


def verify_lfs_rules(repo_id: str, token: str, extensions: set[str]) -> bool:
    if not extensions:
        reporters.line("OK\tNo uploaded training-data extensions require LFS rule checks")
        return True
    info = client.get_contents(repo_id, ".gitattributes", token)
    text = client.decode_inline_content(info if isinstance(info, dict) else None)
    bad = []
    for line in text.splitlines():
        for ext in extensions:
            if line.startswith(f"*{ext} ") and "filter=lfs" in line:
                bad.append(line)
    if bad:
        reporters.line("BAD_LFS_RULES")
        for line in bad:
            reporters.line(f"  {line}")
        return False
    reporters.line("OK\t.gitattributes has no LFS rules for checked extensions")
    return True
