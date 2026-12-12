"""Output channels: the human protocol on stdout, diagnostics on stderr."""

from __future__ import annotations

import re
import sys
import threading
from typing import Any

_SECRET_PATTERN = re.compile(r"(token\s+)[A-Za-z0-9._\-]{8,}", re.IGNORECASE)
_REDACTED = "[REDACTED]"

_MANIFEST_EVENTS = frozenset({"LFS_RULE_MANIFEST", "PREFIX_MANIFEST", "MANIFEST"})

_LOCK = threading.RLock()

#: Secrets registered at runtime (for example the access token) are replaced
#: verbatim in every human, stderr and JSON message.
_SECRETS: list[str] = []

#: When JSON mode is active, human protocol lines are recorded as structured
#: events instead of being written to stdout.
_json_mode = False
_progress_enabled: bool | None = None
_events: list[dict[str, Any]] = []
_artifacts: list[str] = []
_digests: list[str] = []
_data: dict[str, Any] | None = None


def register_secret(secret: str) -> None:
    """Register a literal secret that must never appear in any output."""

    if not secret:
        return
    with _LOCK:
        if secret not in _SECRETS:
            _SECRETS.append(secret)


def redact(text: str) -> str:
    """Return ``text`` with every registered secret and token pattern masked."""

    with _LOCK:
        secrets = list(_SECRETS)
    for secret in secrets:
        text = text.replace(secret, _REDACTED)
    return _SECRET_PATTERN.sub(r"\1" + _REDACTED, text)


def set_json_mode(enabled: bool) -> None:
    """Enable or disable JSON output mode and reset recorded events."""

    global _json_mode, _events, _artifacts, _digests, _data
    with _LOCK:
        _json_mode = enabled
        _events = []
        _artifacts = []
        _digests = []
        _data = None


def set_progress(enabled: bool | None) -> None:
    """Explicitly enable, disable, or auto-detect (None) stderr progress lines."""

    global _progress_enabled
    with _LOCK:
        _progress_enabled = enabled


def json_mode() -> bool:
    """Return whether JSON output mode is active."""

    with _LOCK:
        return _json_mode


def events() -> list[dict[str, Any]]:
    """Return the structured events recorded in JSON mode."""

    with _LOCK:
        return list(_events)


def artifacts() -> list[str]:
    """Return manifest paths produced during the run."""

    with _LOCK:
        return list(_artifacts)


def digests() -> list[str]:
    """Return manifest SHA-256 digests produced during the run."""

    with _LOCK:
        return list(_digests)


def set_data(payload: dict[str, Any]) -> None:
    """Attach structured JSON payload for machine-readable --json consumers."""

    global _data
    with _LOCK:
        _data = payload


def data() -> dict[str, Any] | None:
    """Return structured JSON payload if attached during this run."""

    with _LOCK:
        return _data


def line(text: str) -> None:
    """Emit one human-protocol line, or record it as an event in JSON mode."""

    safe = redact(text)
    with _LOCK:
        if not _json_mode:
            print(safe)
            return
        head, _, tail = safe.partition("\t")
        fields: dict[str, Any] = {}
        values: list[str] = []
        for chunk in tail.split("\t"):
            if not chunk:
                continue
            key, separator, value = chunk.partition("=")
            if separator:
                fields[key] = value
            else:
                values.append(chunk)
        if values:
            fields["values"] = values
        _events.append({"event": head, "fields": fields})
        if head in _MANIFEST_EVENTS:
            _artifacts.append(tail.strip())
        elif head.endswith("_SHA256"):
            _digests.append(tail.strip())


def error(message: str) -> None:
    """Emit one diagnostic line on stderr using the stable ``ERROR:`` prefix."""

    safe = redact(message)
    with _LOCK:
        print(f"ERROR: {safe}", file=sys.stderr)


def note(message: str) -> None:
    """Emit one non-fatal diagnostic line on stderr."""

    safe = redact(message)
    with _LOCK:
        print(safe, file=sys.stderr)


def progress(current: int, total: int, message: str) -> None:
    """Emit a compact progress line on stderr when interactive or explicitly enabled."""

    with _LOCK:
        if _json_mode:
            return
        if _progress_enabled is False:
            return
        if _progress_enabled is None and not sys.stderr.isatty():
            return
        safe = redact(message)
        print(f"[{current}/{total}] {safe}", file=sys.stderr)
