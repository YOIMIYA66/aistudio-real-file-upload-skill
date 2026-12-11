#!/usr/bin/env python3
"""Compatibility shim for the pre-package ``scripts/upload_real_files.py`` entry point.

Every legacy flag keeps working and now routes into :mod:`aistudio_dataset_guard.cli`.
Prefer the installed ``aistudio-guard`` command (or ``python -m aistudio_dataset_guard``).
"""

from __future__ import annotations

import sys
from pathlib import Path


def _load_main():
    try:
        from aistudio_dataset_guard.cli import main
    except ImportError:  # running from a source checkout without installation
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
        from aistudio_dataset_guard.cli import main
    return main


if __name__ == "__main__":
    _load_main()()
