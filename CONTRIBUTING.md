# Contributing to `aistudio-dataset-guard`

Thank you for your interest in improving `aistudio-dataset-guard`!

## Design Principles

1. **Zero extra runtime dependencies**: Keep runtime dependencies strictly limited to `requests>=2.31.0,<3.0.0`. All TOML fallback parsing, JSONL/CSV/TSV profiling, SARIF/HTML reporting, and secret/PII scanning use Python's standard library.
2. **Safety-first defaults**: Create-only uploads by default, TOCTOU snapshot isolation, SHA-256 manifest authorization for destructive or `.gitattributes` operations, and automatic secret redaction across stdout, stderr, and JSON errors.
3. **100% backward compatibility**: Legacy single-script flags (`--repo-id ... --local-dir ...`), TAB output protocols, deterministic exit codes, and `scripts/upload_real_files.py` shim must remain intact.
4. **Strict typing & cross-platform CI**: Code must pass `mypy --strict`, `ruff`, and `pytest` on Ubuntu and Windows across Python 3.9–3.12 (write `\n` explicitly with `write_bytes(...)` in tests to avoid Windows CRLF drift).

## Local Development Setup

```bash
pip install -e ".[dev]"
```

Run the full quality gate before opening a PR:

```bash
ruff check src tests
python -m mypy
pytest --cov=aistudio_dataset_guard
```

Run opt-in live tests against a real AI Studio dataset repository:

```bash
AISTUDIO_LIVE_TEST=1 AISTUDIO_ACCESS_TOKEN=... AISTUDIO_LIVE_REPO_ID=Owner/repo \
  pytest -m live -v
```

## Architecture Overview

See [`docs/architecture.md`](docs/architecture.md) for the module map, exit code contract, and `--json` schema.
