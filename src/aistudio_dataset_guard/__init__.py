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
from .lifecycle import diff_snapshots, pull_dataset
from .models import HealthFinding, Report, SyncItem, SyncPlan
from .profiler import profile_dataset, render_stats_markdown
from .receipt import (
    build_receipt,
    load_upload_state,
    save_upload_state,
    verify_against_lock,
    verify_remote_against_lock,
)
from .sanitizer import FixItem, fix_dataset_files, split_dataset_file
from .sarif import build_sarif_report, write_sarif_report
from .sdk import GuardClient
from .security import scan_dataset_files
from .transform import convert_dataset_file, sample_dataset_file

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
    "build_sarif_report",
    "convert_dataset_file",
    "diff_snapshots",
    "fix_dataset_files",
    "load_project_config",
    "load_upload_state",
    "profile_dataset",
    "pull_dataset",
    "render_stats_markdown",
    "sample_dataset_file",
    "save_upload_state",
    "scan_dataset_files",
    "split_dataset_file",
    "verify_against_lock",
    "verify_remote_against_lock",
    "write_sarif_report",
]
