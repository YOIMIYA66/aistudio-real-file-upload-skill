# Dataset README Template

```markdown
# DATASET_NAME

## Overview

This dataset is prepared for AI Studio / PaddlePaddle community usage. It stores real JSONL/JSON/CSV files in the dataset Git repository, not Git LFS pointer files.

## Repository

- AI Studio repo_id: `OWNER/REPO`
- Visibility: public/private
- Main training file: `path/to/train.jsonl`
- Validation file: `path/to/dev.jsonl`

## Directory Structure

```text
DATASET_NAME/
  README.md
  data/
    train.jsonl
    dev.jsonl
```

## File Inventory

| File | Format | Rows | Size | Usage |
| --- | --- | ---: | ---: | --- |
| `data/train.jsonl` | JSONL | N | N bytes | training |
| `data/dev.jsonl` | JSONL | N | N bytes | validation |

## Format

Describe the exact schema.

Example ERNIE SFT:

```json
{"src": ["用户输入"], "tgt": ["期望输出"]}
```

Example chat messages:

```json
{"messages": [{"role": "user", "content": "..."}, {"role": "assistant", "content": "..."}]}
```

## Intended Use

- Fine-tuning / SFT
- Evaluation / demonstration
- Research and teaching

## Not Included

List excluded sources or directories to prevent accidental misuse.

## Limitations and Safety

- The dataset may contain synthetic, filtered, or domain-specific text.
- For medical, legal, finance, or other high-risk domains, outputs must be reviewed by qualified professionals.
- The dataset should not be used as a substitute for professional advice or clinical judgment.

## Upload Verification

Verification date: YYYY-MM-DD

| Check | Result |
| --- | --- |
| Remote file size equals local size | pass |
| `is_lfs:false` | pass |
| No Git LFS pointer text | pass |
| No JSON/JSONL/CSV LFS rules in `.gitattributes` | pass |
| Repository paths use forward slashes | pass |

## License

State the license and any upstream attribution requirements.
```
