# Changelog

## 0.1.0

First packaged release. The pre-package single script is now an installable PyPI CLI and Python SDK.

### Added

- `src/` package layout with modular architecture: `client`, `paths`, `snapshot`,
  `lfs`, `manifest`, `verifier`, `cleanup`, `inspector`, `sdk`, `reporters`,
  `models`, `config`, `exceptions`, `cli`.
- Public Python SDK (`GuardClient`) exported from `aistudio_dataset_guard`.
- Console entry points `aistudio-dataset-guard` and `aistudio-guard`, plus
  `python -m aistudio_dataset_guard`.
- Subcommands:
  - `check` (read-only preflight + `--deep` dataset health inspection for empty files,
    UTF-8, JSON/JSONL syntax, large files, and `.gitattributes` hazards).
  - `upload` (preflight → snapshot → upload → verify, with `--skip-unchanged` Git blob
    SHA deduplication, `--workers` concurrency, and `--branch`).
  - `sync` (Terraform-style `ADD / UPDATE / SKIP / REMOTE_ONLY` diff plan with `--apply`).
  - `verify` (concurrent post-hoc audit of remote files and `.gitattributes`).
  - `clean` (manifest-authorized prefix and backslash cleanup).
  - `init-card` (automated Dataset Card `README.md` generator with real file inventory
    and sample schema detection).
  - `doctor` (environment, dependency, token, and endpoint health check).
- `--json` machine contract: stdout carries a single JSON document; progress and
  diagnostics stay on stderr; secrets are redacted across all channels including JSON errors.
- Deterministic exit codes: `0` ok, `1` remote/IO, `2` usage, `10` preflight,
  `20` verification, `30` snapshot drift, `40` manifest authorization.
- Thread-local `requests.Session` connection pooling, bounded retries with exponential
  backoff for idempotent GET requests, and clean `RemoteError` wrapping on write/JSON failures.
- Transactional rollback of `.gitattributes` when a controlled LFS-rule write fails
  after a partial apply, plus hardened LFS rule matching (tabs, case, path globs).
- Hardened CI & PyPI Trusted Publishing workflow with tag/version verification,
  pre-publish test gate, TestPyPI manual dispatch, and automated GitHub Releases.

### Changed

- `scripts/upload_real_files.py` is now a thin compatibility shim; all legacy flags
  and the tab-separated output protocol are unchanged.
- Documentation (`README.md`, `SKILL.md`) now uses PyPI-safe absolute asset URLs and
  recommends the installed CLI.
