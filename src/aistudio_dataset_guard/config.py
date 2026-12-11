"""Environment configuration and access-token handling."""

from __future__ import annotations

import os

from . import reporters
from .exceptions import UsageError, die

TOKEN_ENV = "AISTUDIO_ACCESS_TOKEN"


def token_from_env() -> str:
    """Return the access token from the environment and register it for redaction."""

    token = os.environ.get(TOKEN_ENV, "").strip()
    if not token:
        die(f"Set {TOKEN_ENV} in the current shell first.", UsageError)
    reporters.register_secret(token)
    return token
