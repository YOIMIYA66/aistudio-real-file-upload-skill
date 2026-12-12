"""Layered exceptions with deterministic process exit codes."""

from __future__ import annotations

from typing import NoReturn

from . import reporters


class GuardError(Exception):
    """Base class for every expected failure raised by this package."""

    exit_code: int = 1
    category: str = "error"


class UsageError(GuardError):
    """Invalid arguments, flags, repository identifiers or environment."""

    exit_code = 2
    category = "usage"


class PreflightError(GuardError):
    """A safety preflight check blocked the operation before any remote write."""

    exit_code = 10
    category = "preflight"


class VerificationError(GuardError):
    """Post-upload remote verification failed (size mismatch or LFS pointer)."""

    exit_code = 20
    category = "verification"


class SnapshotDriftError(GuardError):
    """A bound local source changed after it was validated."""

    exit_code = 30
    category = "snapshot-drift"


class ManifestAuthError(GuardError):
    """A manifest authorization digest or scope check failed."""

    exit_code = 40
    category = "manifest-auth"


class RemoteError(GuardError):
    """The remote repository API rejected or failed a request."""

    exit_code = 1
    category = "remote"


def die(message: str, error: type[GuardError] = GuardError) -> NoReturn:
    """Report a fatal condition on stderr and raise the matching exception."""

    reporters.error(message)
    raise error(message)
