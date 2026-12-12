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
from .receipt import (
    build_receipt,
    load_upload_state,
    save_upload_state,
    verify_against_lock,
    verify_remote_against_lock,
)
from .sanitizer import FixItem, fix_dataset_files, split_dataset_file
from .sdk import GuardClient

__version__ = "0.1.0"

__all__ = [
    "FixItem",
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
    "fix_dataset_files",
    "load_project_config",
    "load_upload_state",
    "save_upload_state",
    "split_dataset_file",
    "verify_against_lock",
    "verify_remote_against_lock",
]
