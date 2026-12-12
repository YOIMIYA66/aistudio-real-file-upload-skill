# Architecture & Contracts

## Module Map (`src/aistudio_dataset_guard/`)

| Layer | Modules | Responsibility |
| --- | --- | --- |
| **CLI & UX** | `cli.py`, `formatting.py`, `reporters.py`, `models.py` | 22 subcommands, legacy flag compatibility, `difflib` typo suggestions, `--json` single-document reporter with secret redaction, table/ETA formatting, shell completions |
| **SDK** | `sdk.py` | High-level `GuardClient` programmatic API with TOCTOU snapshot isolation and concurrent operations |
| **Transport** | `client.py`, `config.py`, `paths.py` | Pooled `requests.Session` (`pool_maxsize=32`), adaptive retry with `Retry-After` and idempotent SHA-1 recovery, strict forward-slash path normalization |
| **Safety & Integrity** | `snapshot.py`, `manifest.py`, `lfs.py`, `verifier.py`, `cleanup.py`, `receipt.py` | Symlink/escape rejection, `SpooledTemporaryFile` snapshots, two-phase SHA-256 manifests, `.gitattributes` LFS-rule guard, post-upload verification, `dataset.lock.json`, resumable state files |
| **Data Prep & Audit** | `inspector.py`, `security.py`, `sanitizer.py`, `profiler.py`, `transform.py`, `pipeline.py`, `sarif.py`, `lifecycle.py`, `ignore.py` | Deep health checks, secret/PII scan & redaction, BOM/CRLF/dedupe fixes, sharding, format conversion, deterministic sampling, JSONL corpus filtering, 0–100 readiness audit (HTML/SARIF), declarative pipeline, incremental `pull`/`diff`, Policy-as-Code `.aistudio-guard.toml` |

## Deterministic Exit Code Contract

| Code | Category | Meaning |
| --- | --- | --- |
| `0` | — | Success |
| `1` | `remote` / `error` | Remote API, network, or unexpected I/O failure |
| `2` | `usage` | Invalid CLI arguments, unknown command, or missing required parameter |
| `10` | `preflight` | Local/remote preflight failure, secret/PII exposure, or policy gate rejection |
| `20` | `verification` | Post-upload size/LFS/pointer verification or lockfile drift failure |
| `30` | `snapshot_drift` | Local file changed during TOCTOU snapshot validation |
| `40` | `manifest_auth` | Missing, tampered, or mismatched SHA-256 authorization manifest |

## `--json` Output Contract

When `--json` is supplied, stdout emits **exactly one** JSON object; progress and diagnostics go to stderr:

```json
{
  "tool": "aistudio-dataset-guard",
  "version": "1.0.0rc1",
  "status": "ok",
  "code": 0,
  "category": null,
  "errors": [],
  "artifacts": [],
  "digests": [],
  "events": [],
  "data": {}
}
```

`data` is included on analytical commands (`audit`, `stats`, `diff`, `filter`, `pipeline`, `check`, `scan`, `split`, `pull`, `convert`, `sample`) and omitted when unset.
