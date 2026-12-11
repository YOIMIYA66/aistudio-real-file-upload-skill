"""Safety-first dataset upload guard for Baidu AI Studio dataset repositories."""

from __future__ import annotations

from .exceptions import (
    GuardError,
    ManifestAuthError,
    PreflightError,
    RemoteError,
    SnapshotDriftError,
    UsageError,
    VerificationError,
)
from .models import HealthFinding, Report, SyncItem, SyncPlan
from .sdk import GuardClient

__version__ = "0.1.0"

__all__ = [
    "GuardClient",
    "GuardError",
    "HealthFinding",
    "ManifestAuthError",
    "PreflightError",
    "RemoteError",
    "Report",
    "SnapshotDriftError",
    "SyncItem",
    "SyncPlan",
    "UsageError",
    "VerificationError",
    "__version__",
]
