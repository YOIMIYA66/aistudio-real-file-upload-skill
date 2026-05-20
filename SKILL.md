---
name: aistudio-real-file-upload
description: Upload real files to Baidu AI Studio / PaddlePaddle dataset Git repositories and avoid Git LFS pointer traps. Use when working with AI Studio dataset repos, PaddlePaddle community uploads, aistudio-sdk upload issues, LFS pointer files, JSONL/CSV training data, dataset README publication, or errors such as waiting_data, preupload 404, trainDataFiles file not found, is_lfs:true, and repository files that are only 100-byte LFS pointers.
---

# AI Studio Real File Upload

Use this skill when uploading training data, dataset assets, or README files to AI Studio dataset Git repositories. The goal is to ensure the repository stores real file content, not Git LFS pointer text.

## Rules

1. Keep `AISTUDIO_ACCESS_TOKEN` only in the current shell environment. Do not write it to notebooks, README files, logs, git URLs, or command examples with real values.
2. Use the dataset detail page `repo_id`, for example `SylvanL/MedRecord-GraphNorm-CN`. Do not guess from display names or numeric dataset IDs.
3. Use forward-slash paths in the repository: `lora/messages_train.jsonl`, not `lora\messages_train.jsonl`.
4. Remove LFS rules for training-data extensions before uploading real files. At minimum check `*.jsonl`, `*.json`, and `*.csv`.
5. Verify by file size and pointer content. `is_lfs:false` alone is not enough; a 100-byte file can still be an LFS pointer.
6. If training fails with `trainDataFiles 指定的文件不存在`, verify the exact repo path, then retry with a short root filename such as `train.jsonl`.

## Standard Workflow

Set token in the current shell:

```powershell
$env:AISTUDIO_ACCESS_TOKEN = "your_token_here"
```

Upload a folder as real files:

```powershell
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-dir "D:/path/to/processed" `
  --remove-lfs-rules `
  --verify `
  --delete-backslash-paths
```

Upload one file:

```powershell
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-file "D:/path/to/train.jsonl" `
  --path-in-repo train.jsonl `
  --remove-lfs-rules `
  --verify
```

Delete a whole folder prefix safely:

```powershell
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --delete-prefix data/ `
  --dry-run

python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --delete-prefix data/ `
  --confirm-delete
```

Publish or update dataset README:

```powershell
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-file README.md `
  --path-in-repo README.md `
  --verify
```

## Validation Checklist

After upload, confirm all target files meet every condition:

- repository path uses `/`
- remote size equals local size
- `is_lfs` is `false`
- decoded content is not a Git LFS pointer beginning with `version https://git-lfs.github.com/spec/v1`
- `.gitattributes` has no LFS rules for uploaded training-data extensions
- no mistaken backslash paths remain in the repo

For deletion requests, always preview with `--dry-run` before `--confirm-delete`. Never delete a prefix unless the user explicitly names the target repo and prefix.

## Troubleshooting

| Symptom | Likely Cause | Fix |
| --- | --- | --- |
| Remote file is about 100 bytes | Git LFS pointer text was uploaded instead of real content | Run with `--remove-lfs-rules --verify`, then re-upload |
| `is_lfs:true` | `.gitattributes` still routes the extension to LFS | Remove LFS rules for that extension and re-upload |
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
