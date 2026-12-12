"""Structured result models shared by the human, JSON reporters and Python SDK."""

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
    data: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable mapping with stable key order."""

        payload: dict[str, Any] = {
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
        if self.data is not None:
            payload["data"] = self.data
        return payload


@dataclass(frozen=True)
class HealthFinding:
    """One local or remote preflight/health finding."""

    path: str
    severity: str  # "error" | "warning"
    code: str
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
        }


@dataclass(frozen=True)
class SyncItem:
    """One file entry in a sync plan."""

    path: str
    action: str  # "add" | "update" | "skip" | "remote_only"
    local_sha: str | None = None
    remote_sha: str | None = None
    size: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "action": self.action,
            "local_sha": self.local_sha,
            "remote_sha": self.remote_sha,
            "size": self.size,
        }


@dataclass
class SyncPlan:
    """Diff plan comparing a local directory against a remote dataset repository."""

    repo_id: str
    branch: str
    items: list[SyncItem] = field(default_factory=list)

    @property
    def to_add(self) -> list[SyncItem]:
        return [item for item in self.items if item.action == "add"]

    @property
    def to_update(self) -> list[SyncItem]:
        return [item for item in self.items if item.action == "update"]

    @property
    def unchanged(self) -> list[SyncItem]:
        return [item for item in self.items if item.action == "skip"]

    @property
    def remote_only(self) -> list[SyncItem]:
        return [item for item in self.items if item.action == "remote_only"]

    def summary(self) -> dict[str, int]:
        return {
            "add": len(self.to_add),
            "update": len(self.to_update),
            "skip": len(self.unchanged),
            "remote_only": len(self.remote_only),
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "repo_id": self.repo_id,
            "branch": self.branch,
            "summary": self.summary(),
            "items": [item.as_dict() for item in self.items],
        }
