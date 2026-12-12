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
from .ignore import ProjectConfig, load_project_config
from .models import HealthFinding, Report, SyncItem, SyncPlan
from .receipt import build_receipt, verify_against_lock, verify_remote_against_lock
from .sdk import GuardClient

__version__ = "0.1.0"

__all__ = [
    "GuardClient",
    "GuardError",
    "HealthFinding",
    "ManifestAuthError",
    "PreflightError",
    "ProjectConfig",
    "RemoteError",
    "Report",
    "SnapshotDriftError",
    "SyncItem",
    "SyncPlan",
    "UsageError",
    "VerificationError",
    "__version__",
    "build_receipt",
    "load_project_config",
    "verify_against_lock",
    "verify_remote_against_lock",
]
