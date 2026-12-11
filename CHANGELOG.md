# Changelog

## 0.1.0

First packaged release. The pre-package single script is now an installable CLI.

### Added

- `src/` package layout with one module per concern: `client`, `paths`, `snapshot`,
  `lfs`, `manifest`, `verifier`, `cleanup`, `reporters`, `models`, `config`,
  `exceptions`, `cli`.
- Console entry points `aistudio-dataset-guard` and `aistudio-guard`, plus
  `python -m aistudio_dataset_guard`.
- Subcommands: `check` (read-only preflight), `upload`, `verify`, `clean`, `doctor`.
- `--json` machine contract: stdout carries a single JSON document; progress and
  diagnostics stay on stderr.
- Deterministic exit codes: `0` ok, `1` remote/IO, `2` usage, `10` preflight,
  `20` verification, `30` snapshot drift, `40` manifest authorization.
- Layered exceptions (`GuardError` and subclasses) instead of `SystemExit` inside
  library code.
- Bounded retries with exponential backoff for idempotent GET requests only.
- Transactional rollback of `.gitattributes` when a controlled LFS-rule write fails
  after a partial apply.
- Mandatory token redaction in every human, stderr and JSON message.
- `pyproject.toml`, `LICENSE` (MIT), CI workflow with isolated wheel smoke test,
  and a PyPI Trusted Publishing workflow.
- Tests expanded from 47 to 112: path rejections, manifest authorization tampering,
  LFS rollback, retry behaviour and the CLI JSON/exit-code contract.

### Changed

- `scripts/upload_real_files.py` is now a thin compatibility shim; all legacy flags
  and the tab-separated output protocol are unchanged.
- Documentation (`README.md`, `SKILL.md`) now recommends the installed CLI.

### Notes

- Requires Python 3.9 or newer; the only runtime dependency is `requests`.
- Rollback covers a failed or partially applied `.gitattributes` write. A
  successfully applied configuration change is not reverted when a later file
  upload fails, because the change was explicitly authorized by manifest digest.
