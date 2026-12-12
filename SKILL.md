---
name: aistudio-real-file-upload
description: Upload real files to Baidu AI Studio / PaddlePaddle dataset Git repositories and avoid Git LFS pointer traps. Use when working with AI Studio dataset repos, PaddlePaddle community uploads, aistudio-sdk upload issues, LFS pointer files, JSONL/CSV training data, dataset README publication, or errors such as waiting_data, preupload 404, trainDataFiles file not found, is_lfs:true, and repository files that are only 100-byte LFS pointers.
---

# AI Studio Real File Upload

Use this skill when uploading training data, dataset assets, or README files to AI Studio dataset Git repositories. The goal is to ensure the repository stores real file content, not Git LFS pointer text.

## Rules

1. Keep `AISTUDIO_ACCESS_TOKEN` only in the current shell environment. Do not write it to notebooks, README files, logs, git URLs, or command examples with real values.
2. Use the dataset detail page `repo_id`, for example `SylvanL/MedRecord-GraphNorm-CN`. Do not guess from display names or numeric dataset IDs.
3. Use forward-slash **file** paths in the repository: `lora/messages_train.jsonl`, not `lora\messages_train.jsonl`. Upload targets that end in `/` or `\` are rejected instead of being silently changed into a different filename. Directory-prefix operations have a separate normalizer.
4. Uploads are create-only by default. If a target already exists, stop before any remote write. Use `--overwrite-existing` only when replacement is explicitly intended; for a single important file, also pass the approved `--expected-remote-sha`.
5. Treat `.gitattributes` as a separate repository-configuration write, not an ordinary upload target (including nested copies). `--remove-lfs-rules` may be used during upload preflight to detect matching rules, but if any rule would change the script stops before all writes and records the exact rule set, current `.gitattributes` SHA, and replacement digest in a unique manifest. Modify it only after the user explicitly authorizes the displayed change and manifest digest; confirmation must supply that unchanged manifest, its SHA-256, and the approved remote SHA. Do not infer config-write authority from an upload request.
6. When checking/removing LFS rules, default to the training-data extensions actually present in this upload. Do not broaden `.gitattributes` changes to unrelated `.jsonl`, `.json`, or `.csv` rules unless the user explicitly supplies `--extensions` for that broader scope.
7. Verify by file size and pointer content. `is_lfs:false` alone is not enough; a 100-byte file can still be an LFS pointer.
8. If training fails with `trainDataFiles 指定的文件不存在`, verify the exact repo path, then retry with a short root filename such as `train.jsonl`.

## Standard Workflow

Set token in the current shell:

```powershell
$env:AISTUDIO_ACCESS_TOKEN = "your_token_here"
```

Upload a folder as real files. The script first preflights every remote target. `--remove-lfs-rules` is safe to include as a detector: when no matching LFS rule exists, upload continues; when a rule would require a `.gitattributes` write, the command stops before changing `.gitattributes` or uploading any file and prints the exact configuration change that needs separate authorization.

Before the first remote configuration or upload write, the script reads and validates every bound local source into a private temporary snapshot. If any source identity has changed, the command stops before writes. Uploads and size verification use the captured bytes, so later local saves do not change the upload. Large upload sets spill to temporary disk storage, which is released when the command finishes or fails. Remote writes remain separate API operations; a later network or remote-SHA failure can leave earlier approved operations applied.

```powershell
$lfsManifest = Join-Path $env:TEMP ("aistudio-lfs-rule-change-{0}.json" -f [guid]::NewGuid().ToString("N"))
aistudio-guard `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-dir "D:/path/to/processed" `
  --remove-lfs-rules `
  --lfs-rule-manifest $lfsManifest `
  --verify
```

Upload one new file:

```powershell
$lfsManifest = Join-Path $env:TEMP ("aistudio-lfs-rule-change-{0}.json" -f [guid]::NewGuid().ToString("N"))
aistudio-guard `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-file "D:/path/to/train.jsonl" `
  --path-in-repo train.jsonl `
  --remove-lfs-rules `
  --lfs-rule-manifest $lfsManifest `
  --verify
```

If either command stops with `GITATTRIBUTES_CHANGE`, show the displayed `REMOVE_LFS_RULE` lines, remote SHA, manifest path, and `LFS_RULE_MANIFEST_SHA256` to the user. Only after explicit authorization of that exact repository-config change, rerun the same upload with the unchanged manifest and approved values:

```powershell
$approvedGitAttributesSha = Read-Host "Approved .gitattributes SHA"
$approvedLfsManifestSha256 = Read-Host "Approved LFS_RULE_MANIFEST_SHA256"
aistudio-guard `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-file "D:/path/to/train.jsonl" `
  --path-in-repo train.jsonl `
  --remove-lfs-rules `
  --confirm-lfs-rule-change `
  --expected-gitattributes-sha $approvedGitAttributesSha `
  --lfs-rule-manifest $lfsManifest `
  --lfs-rule-manifest-sha256 $approvedLfsManifestSha256 `
  --verify
```

The confirmation is bound to both remote state and the locally approved change. If `.gitattributes`, the selected extensions, the removed rule lines, the replacement content, or the manifest bytes change after preview, the script refuses the write and requires a new preview/authorization.

Add `--dry-run` to validate targets and approved changes without any remote upload, configuration write, or deletion. It does not run post-upload verification; previews may still create the explicitly requested local manifest.

Replace an existing single file only when replacement is part of the user's request. First read the current remote SHA, then bind the overwrite to it. If the upload also encounters an LFS-rule change, that configuration write still needs the separate authorization flow above.

```powershell
$approvedRemoteSha = Read-Host "Approved current remote SHA"
$lfsManifest = Join-Path $env:TEMP ("aistudio-lfs-rule-change-{0}.json" -f [guid]::NewGuid().ToString("N"))
aistudio-guard `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-file "D:/path/to/train.jsonl" `
  --path-in-repo train.jsonl `
  --overwrite-existing `
  --expected-remote-sha $approvedRemoteSha `
  --remove-lfs-rules `
  --lfs-rule-manifest $lfsManifest `
  --verify
```

For a deliberate bulk replacement, `--overwrite-existing` authorizes only upload targets discovered by the current invocation; the preflight prints every existing target and SHA before any write. A concurrent remote change after preflight is rejected by the Git contents API because the write remains bound to the preflight SHA.

Delete a whole folder prefix safely. Prefix cleanup is a separate destructive mode: preview creates a unique path/SHA authorization manifest and never uploads files in the same invocation.

```powershell
$prefixManifest = Join-Path $env:TEMP ("aistudio-prefix-cleanup-{0}.json" -f [guid]::NewGuid().ToString("N"))
aistudio-guard `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --delete-prefix data/ `
  --delete-prefix-manifest $prefixManifest
```

Only after the user explicitly authorizes the displayed prefix path/SHA pairs and `PREFIX_MANIFEST_SHA256`, confirm against that exact digest. Confirmation never rescans the prefix to expand the candidate set; it skips entries already deleted by a prior attempt and stops if any remaining object changed:

```powershell
$approvedPrefixManifestSha256 = Read-Host "Approved PREFIX_MANIFEST_SHA256"
aistudio-guard `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --delete-prefix data/ `
  --confirm-delete `
  --delete-prefix-manifest $prefixManifest `
  --delete-prefix-manifest-sha256 $approvedPrefixManifestSha256
```

Preview exact mistaken Windows backslash paths without deleting them:

Backslash cleanup is a separate mode: these commands inspect or delete exact remote backslash paths and do not upload local files. Preview writes a new local manifest containing the repository ID and each exact path/SHA pair, prints its SHA-256, and refuses to overwrite an existing manifest.

```powershell
$manifest = Join-Path $env:TEMP ("aistudio-backslash-cleanup-{0}.json" -f [guid]::NewGuid().ToString("N"))
aistudio-guard `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-dir "D:/path/to/processed" `
  --delete-backslash-paths `
  --backslash-manifest $manifest
```

Only after the user explicitly authorizes the displayed path/SHA pairs and `MANIFEST_SHA256`, confirm against that exact digest. Confirmation does not rescan the local directory or add newly discovered remote paths. It skips entries already deleted by a prior attempt and stops if any remaining authorized SHA has changed:

```powershell
$approvedManifestSha256 = Read-Host "Approved MANIFEST_SHA256"
aistudio-guard `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --delete-backslash-paths `
  --confirm-delete-backslash-paths `
  --backslash-manifest $manifest `
  --backslash-manifest-sha256 $approvedManifestSha256
```

Publish a new dataset README:

```powershell
aistudio-guard `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-file README.md `
  --path-in-repo README.md `
  --verify
```

Updating an existing README is an overwrite and follows the same `--overwrite-existing` / current-SHA rule as other existing files.

## Validation Checklist

After upload, confirm all target files meet every condition:

- repository file path uses `/` and does not end in a separator
- remote size equals local size
- `is_lfs` is `false`
- decoded content is not a Git LFS pointer beginning with `version https://git-lfs.github.com/spec/v1`
- `.gitattributes` has no LFS rules for the training-data extensions actually handled by this upload
- every `.gitattributes` change was separately previewed and authorized against its unique manifest digest and remote SHA

Before any upload write, the target preflight must complete for the entire upload set. Existing targets are rejected unless overwrite is explicitly requested; a single-file overwrite can be pinned to its approved SHA. A repository-config change is not part of file-upload authority: matching LFS-rule removal is preview-only until the user approves the unique manifest digest and exact remote state/change set. For every deletion request, preview the exact targets first and bind approval to the generated manifest digest. Prefix and backslash cleanup both authorize a fixed repository/path/SHA set; confirmation consumes only that set, skips already-deleted entries for safe retries, and refuses changed objects. Never infer deletion or config-write authority from an upload request.

## Troubleshooting

| Symptom | Likely Cause | Fix |
| --- | --- | --- |
| `GITATTRIBUTES_CHANGE` stops the upload | The uploaded extension is routed through LFS and changing repo config needs separate authorization | Show the rules, remote SHA, manifest and digest; after explicit approval confirm with the unchanged manifest, `--lfs-rule-manifest-sha256`, and `--expected-gitattributes-sha` |
| Remote file is about 100 bytes | Git LFS pointer text was uploaded instead of real content | Preview the relevant LFS-rule change, obtain explicit config-write authorization, then re-upload with any required overwrite authorization |
| `is_lfs:true` | `.gitattributes` still routes the uploaded extension to LFS | Preview and explicitly authorize removal of the rule for that uploaded extension, then re-upload |
| Upload target ends in `/` or `\` | A directory-like selector was passed where a file identity is required | Supply the exact file path; use `--delete-prefix` only for prefix operations |
| Upload stops with `Remote upload target already exists` | Create-only safety blocked an overwrite | Confirm replacement is intended; for a single file read its current SHA and use `--overwrite-existing --expected-remote-sha <sha>` |
| `preupload` 404 | Dataset repo does not exist, wrong `repo_id`, or wrong repo type | Create/open the dataset repo in AI Studio and copy the real `repo_id` |
| `trainDataFiles 指定的文件不存在` | Training mount cannot see the path or commit | Use a root short filename like `train.jsonl`, verify, then resubmit |
| File appears as `lora\train.jsonl` | Windows backslash path was sent to Git API | Upload again with `lora/train.jsonl`, then delete mistaken backslash paths |
| Log URL says missing Authorization | AI Studio log API is authenticated | Use a request with `Authorization: Bearer $AISTUDIO_ACCESS_TOKEN` |

## Dataset README Contents

When creating a dataset README, include:

- dataset name and source
- directory tree
- file-level sample counts and sizes
- format description, for example JSONL `messages`, ERNIE `src/tgt`, CSV graph edges
- intended training usage
- exclusions and limitations
- license and safety notes
- exact upload verification summary

Use [`references/dataset_readme_template.md`](references/dataset_readme_template.md) when drafting README files.

## Packaged CLI Subcommands (0.1.0+)

When `aistudio-dataset-guard` is installed, prefer these 22 guarded subcommands (all support `--json` for a single machine-readable JSON document on stdout—including structured `data` payloads for analytical commands—and inherit defaults & quality gates from `.aistudio-guard.toml` / `.guardignore`):

### Preparation, Security & Quality Gates
- `aistudio-guard init [dir] --repo-id OWNER/REPO` — scaffold `.aistudio-guard.toml` (supports policy-as-code `fail_on_warning`, `min_audit_score`, `upload_workers`) and `.guardignore`.
- `aistudio-guard audit <path> [--html report.html] [--sarif audit.sarif] [--min-score 80]` — all-in-one 0–100 Dataset Readiness Score (`A+`–`F`), combining deep health checks, secret/PII scan, and dataset stats into a self-contained HTML report or SARIF 2.1.0 output.
- `aistudio-guard pipeline <dir> [--steps fix,scan,check,stats,audit,lock,card] [--apply]` — declarative fail-fast preparation pipeline with automatic snapshot rebinding after mutating steps.
- `aistudio-guard check <path> [--deep] [--sarif check.sarif] [--fail-on-warning] [--format table]` — read-only preflight (LFS pointers, `.gitattributes` hazard, empty files, UTF-8, JSON/JSONL syntax & duplicates, BOM/CRLF, CSV column consistency, optional remote conflicts).
- `aistudio-guard scan <path> [--redact --apply] [--sarif scan.sarif]` — detect and optionally redact leaked API keys, tokens, emails, phone numbers, and checksum-validated China 18-digit IDs.
- `aistudio-guard stats <path> [--format table|markdown] [--json]` — zero-dependency ML dataset profiler (JSONL records, exact duplicates, percentiles, CJK-aware token estimates, CSV/TSV column null rates).
- `aistudio-guard fix <path> [--dedupe-jsonl] [--apply]` — dry-run/apply repair for UTF-8 BOM, CRLF line endings, blank JSONL lines, and exact JSONL duplicates.
- `aistudio-guard filter <file.jsonl> --output clean.jsonl [--min-chars N] [--max-chars N] [--require-keys k1,k2] [--dedupe-normalized]` — streaming JSONL corpus cleaner with normalized near-dedupe and invalid-line isolation.
- `aistudio-guard split <file> [--max-lines N | --max-mb M]` — stream-split large JSONL/CSV/TSV files into upload-friendly shards while preserving headers.
- `aistudio-guard convert <file> --to jsonl|csv|tsv|openai|sharegpt --output out` — convert between tabular and LLM chat formats.
- `aistudio-guard sample <file> --output train.jsonl [--n N | --ratio R] [--val-ratio V --val-output val.jsonl] [--seed 42]` — deterministic sampling and train/val splitting.

### Guarded Transfer, Sync & Release Verification
- `aistudio-guard upload <path> [--skip-unchanged] [--workers 4] [--upload-workers 1] [--state-file state.json --resume] [--verify] [--receipt receipt.json]` — guarded upload with Git blob SHA deduplication, crash-recovery resume, adaptive retry, real-time throughput/ETA, and cryptographic receipt.
- `aistudio-guard verify <path> [--repo-id OWNER/REPO]` — post-hoc concurrent audit of remote file sizes, `is_lfs` flags, pointer text, and `.gitattributes`.
- `aistudio-guard sync <dir> [--apply --verify --format table]` — Terraform-style `ADD / UPDATE / SKIP / REMOTE_ONLY` diff plan (never deletes remote-only files).
- `aistudio-guard pull <dest_dir> [--repo-id OWNER/REPO] [--prefix data/] [--overwrite]` — concurrent incremental downloader that blocks `is_lfs=true` and LFS pointer files and verifies Git blob SHA-1.
- `aistudio-guard diff <source_a> <source_b> [--format table]` — compare two dataset directories or `dataset.lock.json` snapshots.
- `aistudio-guard ls [--prefix data/] [--format table]` — inspect remote files and Git blob SHAs without downloading.
- `aistudio-guard clean --prefix <dir/> | --backslash --manifest <file> [--manifest-sha256 <sha> --apply]` — manifest-authorized remote cleanup.
- `aistudio-guard lock <dir> --output dataset.lock.json` / `aistudio-guard lock --verify dataset.lock.json [--remote]` — create or verify cryptographic dataset lockfiles locally or zero-download against the remote repository.
- `aistudio-guard init-card <dir> --output README.md` — generate a Dataset Card with real file inventory and sample schema.
- `aistudio-guard doctor [--repo-id OWNER/REPO]` — check Python, `requests`, config, token, endpoint, and optional repo `.gitattributes` status.
- `aistudio-guard completion bash|zsh|powershell` — emit shell completion scripts.
