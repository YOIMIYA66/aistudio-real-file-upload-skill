"""HTTP client for the AI Studio dataset Git contents API."""

from __future__ import annotations

import base64
import sys
import time
from typing import Any
from urllib.parse import quote

try:
    import requests
except ImportError:  # pragma: no cover - dependency guard
    print("Missing dependency: requests. Install with: pip install requests", file=sys.stderr)
    raise

from . import paths
from .exceptions import PreflightError, RemoteError, die

GIT_BASE_URL = "https://git.aistudio.baidu.com"


UTF8_BOM = b"\xef\xbb\xbf"


def api_url(repo_id: str, path: str) -> str:
    repo = quote(paths.normalize_repo_id(repo_id), safe="/")
    repo_path = quote(paths.normalize_repo_path(path), safe="/")
    return f"{GIT_BASE_URL}/api/v1/repos/{repo}/contents/{repo_path}"


def exact_api_url(repo_id: str, path: str) -> str:
    """Build a URL preserving literal backslashes after strict traversal checks."""
    repo = quote(paths.normalize_repo_id(repo_id), safe="/")
    repo_path = quote(paths.validate_exact_repo_path(path), safe="/")
    return f"{GIT_BASE_URL}/api/v1/repos/{repo}/contents/{repo_path}"


def request_json(method: str, url: str, token: str, **kwargs: Any) -> dict[str, Any]:
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"token {token}"
    resp = requests.request(method, url, headers=headers, timeout=180, **kwargs)
    if resp.status_code >= 400:
        die(f"{method} {url} failed: HTTP {resp.status_code}: {resp.text[:500]}", error=RemoteError)
    return resp.json()


RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_GET_ATTEMPTS = 3
BACKOFF_SECONDS = 1.0


def _get_with_retry(url: str, token: str, params: dict[str, str] | None = None) -> Any:
    """GET with bounded retries; only idempotent reads are retried."""

    headers = {"Authorization": f"token {token}"}
    last_error = "unknown failure"
    for attempt in range(1, MAX_GET_ATTEMPTS + 1):
        try:
            resp = requests.get(url, headers=headers, params=params, timeout=60)
        except requests.RequestException as exc:
            last_error = f"request error: {exc}"
            if attempt == MAX_GET_ATTEMPTS:
                die(f"GET {url} failed after {attempt} attempt(s): {exc}", error=RemoteError)
        else:
            if resp.status_code not in RETRY_STATUSES or attempt == MAX_GET_ATTEMPTS:
                return resp
            last_error = f"HTTP {resp.status_code}"
        time.sleep(BACKOFF_SECONDS * (2 ** (attempt - 1)))
    die(f"GET {url} failed after {MAX_GET_ATTEMPTS} attempt(s): {last_error}", error=RemoteError)


def get_contents(
    repo_id: str, path: str, token: str
) -> dict[str, Any] | list[dict[str, Any]] | None:
    url = api_url(repo_id, path)
    resp = _get_with_retry(url, token, params={"ref": "master"})
    if resp.status_code == 404:
        return None
    if resp.status_code >= 400:
        die(f"GET {path} failed: HTTP {resp.status_code}: {resp.text[:500]}", error=RemoteError)
    return resp.json()


def get_exact_contents(repo_id: str, path: str, token: str) -> dict[str, Any] | None:
    url = exact_api_url(repo_id, path)
    resp = _get_with_retry(url, token, params={"ref": "master"})
    if resp.status_code == 404:
        return None
    if resp.status_code >= 400:
        die(
            f"GET exact path {path} failed: HTTP {resp.status_code}: {resp.text[:500]}",
            error=RemoteError,
        )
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
        item_path = paths.normalize_repo_path(item.get("path") or item.get("name") or "")
        if not item_path:
            continue
        if item.get("type") == "dir":
            result.extend(list_repo_file_entries(repo_id, token, item_path))
            continue
        sha = item.get("sha")
        if not isinstance(sha, str) or not sha.strip():
            die(f"Remote path has no stable SHA: {item_path}", error=RemoteError)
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
        die(f"Unable to decode remote inline content: {exc}", error=RemoteError)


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
    body_bytes = raw_bytes[len(bom) :]
    try:
        return raw_bytes, body_bytes.decode("utf-8"), bom
    except UnicodeDecodeError as exc:
        die(
            f"{label} is not valid UTF-8 and cannot be rewritten safely: {exc}",
            error=PreflightError,
        )


def write_file(
    repo_id: str,
    path: str,
    data: bytes,
    token: str,
    message: str,
    authorized_remote_sha: str | None = None,
) -> None:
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
    request_json(
        "DELETE",
        api_url(repo_id, path),
        token,
        json={"branch": "master", "message": message, "sha": sha},
    )


def delete_exact_file_at_sha(repo_id: str, path: str, sha: str, token: str, message: str) -> None:
    request_json(
        "DELETE",
        exact_api_url(repo_id, path),
        token,
        json={"branch": "master", "message": message, "sha": sha},
    )
