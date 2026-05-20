#!/usr/bin/env python3
"""Upload real files to an AI Studio dataset Git repository.

The script writes files through the Git contents API so JSONL/JSON/CSV training
data is stored as real content rather than Git LFS pointer text.
"""

from __future__ import annotations

import argparse
import base64
import os
import sys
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


def die(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def token_from_env() -> str:
    token = os.environ.get(TOKEN_ENV, "").strip()
    if not token:
        die(f"Set {TOKEN_ENV} in the current shell first.")
    return token


def normalize_repo_path(path: str) -> str:
    return path.replace("\\", "/").strip("/")


def api_url(repo_id: str, path: str) -> str:
    repo = quote(repo_id.strip().strip("/"), safe="/")
    repo_path = quote(normalize_repo_path(path), safe="/")
    return f"{GIT_BASE_URL}/api/v1/repos/{repo}/contents/{repo_path}"


def request_json(method: str, url: str, token: str, **kwargs: Any) -> dict[str, Any]:
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"token {token}"
    resp = requests.request(method, url, headers=headers, timeout=180, **kwargs)
    if resp.status_code >= 400:
        die(f"{method} {url} failed: HTTP {resp.status_code}: {resp.text[:500]}")
    return resp.json()


def get_contents(repo_id: str, path: str, token: str) -> dict[str, Any] | None:
    url = api_url(repo_id, path)
    resp = requests.get(url, headers={"Authorization": f"token {token}"}, params={"ref": "master"}, timeout=60)
    if resp.status_code == 404:
        return None
    if resp.status_code >= 400:
        die(f"GET {path} failed: HTTP {resp.status_code}: {resp.text[:500]}")
    return resp.json()


def list_repo_files(repo_id: str, token: str, path: str = "") -> list[str]:
    info = get_contents(repo_id, path, token)
    if not info:
        return []
    items = info if isinstance(info, list) else [info]
    result: list[str] = []
    for item in items:
        item_path = item.get("path") or item.get("name") or ""
        if item.get("type") == "dir":
            result.extend(list_repo_files(repo_id, token, item_path))
        else:
            result.append(normalize_repo_path(item_path))
    return result


def decode_inline_content(info: dict[str, Any] | None) -> str:
    if not info:
        return ""
    raw = (info.get("content") or "").strip()
    if not raw:
        return ""
    try:
        return base64.b64decode(raw).decode("utf-8", errors="replace")
    except Exception:
        return ""


def is_lfs_pointer(text: str) -> bool:
    return text.startswith("version https://git-lfs.github.com/spec/v1") and "\noid sha256:" in text


def write_file(repo_id: str, path: str, data: bytes, token: str, message: str) -> None:
    old = get_contents(repo_id, path, token)
    payload: dict[str, Any] = {
        "branch": "master",
        "message": message,
        "content": base64.b64encode(data).decode("ascii"),
    }
    method = "POST"
    if old:
        payload["sha"] = old.get("sha")
        method = "PUT"
    request_json(method, api_url(repo_id, path), token, json=payload)


def delete_file(repo_id: str, path: str, token: str, message: str) -> bool:
    old = get_contents(repo_id, path, token)
    if not old:
        return False
    payload = {"branch": "master", "message": message, "sha": old["sha"]}
    request_json("DELETE", api_url(repo_id, path), token, json=payload)
    return True


def remove_lfs_rules(repo_id: str, token: str, extensions: set[str]) -> list[str]:
    info = get_contents(repo_id, ".gitattributes", token)
    if not info:
        return []
    text = decode_inline_content(info)
    kept: list[str] = []
    removed: list[str] = []
    patterns = {f"*{ext} " for ext in extensions}
    for line in text.splitlines():
        if any(line.startswith(pattern) and "filter=lfs" in line for pattern in patterns):
            removed.append(line)
        else:
            kept.append(line)
    if not removed:
        return []
    new_text = "\n".join(kept).rstrip() + "\n"
    payload = {
        "branch": "master",
        "message": "chore: store dataset text files as plain files",
        "sha": info["sha"],
        "content": base64.b64encode(new_text.encode("utf-8")).decode("ascii"),
    }
    request_json("PUT", api_url(repo_id, ".gitattributes"), token, json=payload)
    return removed


def iter_files(local_dir: Path) -> list[tuple[Path, str]]:
    result: list[tuple[Path, str]] = []
    for path in sorted(local_dir.rglob("*")):
        if path.is_file():
            rel = path.relative_to(local_dir).as_posix()
            result.append((path, rel))
    return result


def verify_file(repo_id: str, local_path: Path, repo_path: str, token: str) -> bool:
    info = get_contents(repo_id, repo_path, token)
    if not info:
        print(f"BAD\t{repo_path}\tmissing")
        return False
    remote_size = info.get("size")
    local_size = local_path.stat().st_size
    pointer = is_lfs_pointer(decode_inline_content(info))
    is_lfs = info.get("is_lfs")
    ok = remote_size == local_size and is_lfs is False and not pointer
    status = "OK" if ok else "BAD"
    print(f"{status}\t{repo_path}\tlocal={local_size}\tremote={remote_size}\tis_lfs={is_lfs}\tpointer={pointer}")
    return ok


def verify_lfs_rules(repo_id: str, token: str, extensions: set[str]) -> bool:
    info = get_contents(repo_id, ".gitattributes", token)
    text = decode_inline_content(info)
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


def delete_prefix(repo_id: str, token: str, prefix: str, confirm: bool, dry_run: bool) -> None:
    normalized = normalize_repo_path(prefix)
    if not normalized:
        die("--delete-prefix cannot be empty")
    files = list_repo_files(repo_id, token, normalized)
    if not files:
        print(f"NO_MATCH\t{normalized}")
        return
    print(f"DELETE_PREFIX\t{normalized}\t{len(files)} file(s)")
    for path in files:
        print(f"  {path}")
    if dry_run:
        print("DRY_RUN\tNo files deleted.")
        return
    if not confirm:
        die("Deletion requires --confirm-delete. Re-run with --dry-run first if unsure.")
    for path in files:
        delete_file(repo_id, path, token, f"delete folder prefix {normalized}: {path}")
        print(f"DELETED\t{path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload real files to AI Studio dataset Git repositories.")
    parser.add_argument("--repo-id", required=True, help="AI Studio dataset repo_id, for example Owner/repo_name")
    group = parser.add_mutually_exclusive_group(required=False)
    group.add_argument("--local-dir", help="Local directory to upload recursively")
    group.add_argument("--local-file", help="Single local file to upload")
    parser.add_argument("--path-in-repo", help="Target repo path for --local-file")
    parser.add_argument("--delete-prefix", help="Delete all files under this repository prefix, for example data/")
    parser.add_argument("--confirm-delete", action="store_true", help="Actually delete files matched by --delete-prefix")
    parser.add_argument("--dry-run", action="store_true", help="Preview destructive actions without changing the repository")
    parser.add_argument("--remove-lfs-rules", action="store_true", help="Remove LFS rules for uploaded file extensions")
    parser.add_argument("--verify", action="store_true", help="Verify remote sizes, is_lfs and pointer content after upload")
    parser.add_argument("--delete-backslash-paths", action="store_true", help="Delete mistaken repo paths containing backslashes")
    parser.add_argument("--extensions", default=".jsonl,.json,.csv", help="Comma-separated extensions to remove/check LFS rules for")
    args = parser.parse_args()

    token = token_from_env()
    extensions = {ext.strip().lower() for ext in args.extensions.split(",") if ext.strip()}

    if args.delete_prefix:
        delete_prefix(args.repo_id, token, args.delete_prefix, args.confirm_delete, args.dry_run)
        if not args.local_dir and not args.local_file:
            return

    if args.local_dir:
        root = Path(args.local_dir).resolve()
        if not root.is_dir():
            die(f"Directory not found: {root}")
        files = iter_files(root)
    elif args.local_file:
        local = Path(args.local_file).resolve()
        if not local.is_file():
            die(f"File not found: {local}")
        target = normalize_repo_path(args.path_in_repo or local.name)
        files = [(local, target)]
    else:
        die("Provide --local-dir, --local-file, or --delete-prefix.")

    if args.remove_lfs_rules:
        removed = remove_lfs_rules(args.repo_id, token, extensions)
        for line in removed:
            print(f"REMOVED_LFS_RULE\t{line}")

    failures = 0
    for local_path, repo_path in files:
        repo_path = normalize_repo_path(repo_path)
        data = local_path.read_bytes()
        write_file(args.repo_id, repo_path, data, token, f"upload real file {repo_path}")
        print(f"UPLOADED\t{repo_path}\t{len(data)} bytes")

    if args.delete_backslash_paths and args.local_dir:
        root = Path(args.local_dir).resolve()
        for local_path, _repo_path in files:
            mistaken = os.path.relpath(local_path, root)
            if "\\" in mistaken:
                if delete_file(args.repo_id, mistaken, token, f"remove mistaken backslash path {mistaken}"):
                    print(f"DELETED_BACKSLASH_PATH\t{mistaken}")

    if args.verify:
        for local_path, repo_path in files:
            if not verify_file(args.repo_id, local_path, normalize_repo_path(repo_path), token):
                failures += 1
        if not verify_lfs_rules(args.repo_id, token, extensions):
            failures += 1

    if failures:
        die(f"Verification failed for {failures} check(s).")
    print(f"DONE\t{len(files)} file(s)\t{args.repo_id}")


if __name__ == "__main__":
    main()
