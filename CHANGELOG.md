# Changelog

## 0.1.0

First packaged release. The pre-package single script is now a full-featured PyPI CLI and Python SDK with zero extra runtime dependencies beyond `requests`.

### Added

- `src/` package layout with modular architecture: `client`, `paths`, `snapshot`,
  `lfs`, `manifest`, `verifier`, `cleanup`, `inspector`, `ignore`, `receipt`,
  `formatting`, `sdk`, `reporters`, `models`, `config`, `exceptions`, `cli`.
- Public Python SDK (`GuardClient`, `load_project_config`, `build_receipt`,
  `verify_against_lock`) exported from `aistudio_dataset_guard`.
- Project-level configuration auto-discovery (`.aistudio-guard.toml`,
  `aistudio-guard.toml`, or `[tool.aistudio-guard]` in `pyproject.toml`, with a
  zero-dependency TOML fallback for Python 3.9/3.10).
- `.guardignore` and repeatable `--exclude` glob filtering across `check`, `upload`,
  `sync`, `verify`, and `lock`.
- Subcommands:
  - `check` (read-only preflight + `--deep` dataset health inspection + `--format table`).
  - `upload` (preflight → snapshot → upload → verify, with `--skip-unchanged`,
    `--workers`, `--branch`, `--exclude`, and `--receipt`).
  - `sync` (Terraform-style `ADD / UPDATE / SKIP / REMOTE_ONLY` diff plan with
    `--format table`, `--apply`, and `--receipt`).
  - `ls` (list remote dataset files and Git blob SHAs with `--prefix` and `--format table`).
  - `verify` (concurrent post-hoc audit of remote files and `.gitattributes`).
  - `lock` (generate and verify cryptographic `dataset.lock.json` files).
  - `clean` (manifest-authorized prefix and backslash cleanup).
  - `init-card` (automated Dataset Card `README.md` generator with real file inventory
    and sample schema detection).
  - `doctor` (environment, config, token, endpoint, and optional `--repo-id` probe).
  - `completion` (`bash`, `zsh`, and `powershell` completion scripts).
- Thread-local `requests.Session` connection pooling, `Retry-After` header support,
  streaming `git_blob_sha_file()`, and bounded exponential backoff for idempotent GETs.
- Transactional rollback of `.gitattributes` and hardened LFS rule matching.
- Mandatory secret redaction across human stdout, stderr, and JSON `errors`.

### Changed

- `scripts/upload_real_files.py` is now a thin compatibility shim; all legacy flags
  and the tab-separated output protocol are unchanged.
- Documentation (`README.md`) now uses PyPI-safe absolute asset URLs.
