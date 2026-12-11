"""Output channels: the human protocol on stdout, diagnostics on stderr."""

from __future__ import annotations

import re
import sys
from typing import Any

_SECRET_PATTERN = re.compile(r"(token\s+)[A-Za-z0-9._\-]{8,}", re.IGNORECASE)
_REDACTED = "[REDACTED]"

_MANIFEST_EVENTS = frozenset({"LFS_RULE_MANIFEST", "PREFIX_MANIFEST", "MANIFEST"})

#: Secrets registered at runtime (for example the access token) are replaced
#: verbatim in every human, stderr and JSON message.
_SECRETS: list[str] = []

#: When JSON mode is active, human protocol lines are recorded as structured
#: events instead of being written to stdout.
_json_mode = False
_events: list[dict[str, Any]] = []
_artifacts: list[str] = []
_digests: list[str] = []


def register_secret(secret: str) -> None:
    """Register a literal secret that must never appear in any output."""

    if secret and secret not in _SECRETS:
        _SECRETS.append(secret)


def redact(text: str) -> str:
    """Return ``text`` with every registered secret and token pattern masked."""

    for secret in _SECRETS:
        text = text.replace(secret, _REDACTED)
    return _SECRET_PATTERN.sub(r"\1" + _REDACTED, text)


def set_json_mode(enabled: bool) -> None:
    """Enable or disable JSON output mode and reset recorded events."""

    global _json_mode, _events, _artifacts, _digests
    _json_mode = enabled
    _events = []
    _artifacts = []
    _digests = []


def json_mode() -> bool:
    """Return whether JSON output mode is active."""

    return _json_mode


def events() -> list[dict[str, Any]]:
    """Return the structured events recorded in JSON mode."""

    return list(_events)


def artifacts() -> list[str]:
    """Return manifest paths produced during the run."""

    return list(_artifacts)


def digests() -> list[str]:
    """Return manifest SHA-256 digests produced during the run."""

    return list(_digests)


def line(text: str) -> None:
    """Emit one human-protocol line, or record it as an event in JSON mode."""

    if not _json_mode:
        print(redact(text))
        return
    safe = redact(text)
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

    print(f"ERROR: {redact(message)}", file=sys.stderr)


def note(message: str) -> None:
    """Emit one non-fatal diagnostic line on stderr."""

    print(redact(message), file=sys.stderr)
