"""Structured result models shared by the human and JSON reporters."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Report:
    """One machine-readable run summary."""

    tool: str
    version: str
    status: str
    code: int
    category: str | None = None
    errors: list[str] = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)
    digests: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable mapping with stable key order."""

        return {
            "tool": self.tool,
            "version": self.version,
            "status": self.status,
            "code": self.code,
            "category": self.category,
            "errors": list(self.errors),
            "artifacts": list(self.artifacts),
            "digests": list(self.digests),
            "events": list(self.events),
        }
