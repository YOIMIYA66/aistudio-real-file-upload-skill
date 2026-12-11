# AI Studio Dataset Guard

[![Codex Skill](https://raw.githubusercontent.com/YOIMIYA66/aistudio-real-file-upload-skill/main/docs/assets/badges/codex-skill.svg)](https://github.com/YOIMIYA66/aistudio-real-file-upload-skill/blob/main/SKILL.md)
[![Baidu AI Studio](https://raw.githubusercontent.com/YOIMIYA66/aistudio-real-file-upload-skill/main/docs/assets/badges/platform-baidu-ai-studio.svg)](#快速开始)
[![Verified Real Files](https://raw.githubusercontent.com/YOIMIYA66/aistudio-real-file-upload-skill/main/docs/assets/badges/guard-no-lfs-pointer-sha-256-manifest.svg)](#六项安全能力)

**给飞桨 AI Studio / 星河社区数据集仓库用的"安全上传守卫"：上传前预检、深度数据体检、Git LFS 防护、增量同步、上传后并发校验、Manifest SHA-256 授权清理与 Dataset Card 生成。**

`aistudio-sdk` 解决"怎么上传"，本项目解决"**绝不静默上传坏文件或 LFS Pointer，绝不无授权删除远端数据，大目录也能并发预检与断点续传**"。

## 为什么不是官方 `aistudio-sdk`

| 能力 | `aistudio-sdk` | `aistudio-dataset-guard` |
| :--- | :---: | :---: |
| 基础数据集上传 | ✅ | ✅ |
| Git LFS 规则检测与受控修改（含失败回滚） | ❌ | ✅ |
| 上传前远端目标冲突预检与深度数据体检（`check --deep`） | ❌ | ✅ |
| 增量同步与断点续传（`--skip-unchanged` / `sync` 计划） | ❌ | ✅ |
| 连接池复用与并发只读预检/校验（`--workers`） | ❌ | ✅ |
| 本地文件身份绑定与内容快照保护（防 TOCTOU） | ❌ | ✅ |
| Manifest SHA-256 授权的远端清理（默认只校验） | ❌ | ✅ |
| Agent / CI 友好的 `--json` 输出、确定性退出码与 Python SDK | ❌ | ✅ |

## 安装

```bash
pipx install aistudio-dataset-guard      # 推荐：隔离环境
# 或
pip install aistudio-dataset-guard
```

安装后得到两个等价命令：`aistudio-dataset-guard`（主）与 `aistudio-guard`（短别名），也可以 `python -m aistudio_dataset_guard`。

唯一运行依赖是 `requests`。Token 只通过环境变量注入，切勿写入脚本、README 或 Git URL：

```powershell
# PowerShell
$env:AISTUDIO_ACCESS_TOKEN = "your_token_here"
```

```bash
# Bash / Zsh
export AISTUDIO_ACCESS_TOKEN="your_token_here"
```

## 快速开始

```bash
# 1. 纯只读预检 + 深度数据体检（LFS Pointer、空文件、非法 UTF-8、断行 JSONL、大文件预警）
aistudio-guard check ./processed --deep --repo-id <owner>/<dataset-repo>

# 2. 受保护上传闭环（自动跳过远端 Git blob SHA 相同的未变更文件，支持断点续传）
aistudio-guard upload ./processed --repo-id <owner>/<dataset-repo> --skip-unchanged --verify

# 3. Terraform 风格差异计划（先看 ADD / UPDATE / SKIP / REMOTE_ONLY，再决定是否 --apply）
aistudio-guard sync ./processed --repo-id <owner>/<dataset-repo>
aistudio-guard sync ./processed --repo-id <owner>/<dataset-repo> --apply --verify

# 4. 一键生成带真实文件清单与样本 Schema 的 Dataset Card
aistudio-guard init-card ./processed --repo-id <owner>/<dataset-repo> --output ./processed/README.md

# 5. 事后独立并发审计（不上传，只核对远端）
aistudio-guard verify ./processed --repo-id <owner>/<dataset-repo> --workers 4

# 6. 环境自检
aistudio-guard doctor
```

任何子命令都可以加 `--json`：此时 **stdout 只有一份 JSON 文档**，进度与诊断全部走 stderr，且 Token 在所有通道强制脱敏。

## 子命令一览

| 子命令 | 作用 | 写远端 |
| --- | --- | :---: |
| `check <path>` | 只读预检（LFS Pointer、`.gitattributes` 防护、远端冲突；`--deep` 深度体检） | 否 |
| `upload <path>` | 预检 → 快照 → 上传 → 校验，支持 `--skip-unchanged`、`--workers`、`--branch`、`--dry-run` | 是 |
| `sync <dir>` | 对比本地与远端 Git blob SHA，输出 `ADD/UPDATE/SKIP/REMOTE_ONLY` 计划；`--apply` 执行上传 | 仅 `--apply` |
| `verify <path>` | 并发审计远端大小、`is_lfs` 标记与 `.gitattributes` | 否 |
| `clean` | 按 manifest 预览 / 校验 / `--apply` 删除（支持 `--prefix` 与 `--backslash`） | 仅 `--apply` |
| `init-card <dir>` | 扫描本地目录统计文件数、体积、行数与 Schema，生成标准 Dataset Card | 否 |
| `doctor` | 解释器、依赖、Token、端点健康自检 | 否 |

## 六项安全能力

1. **上传前预检**：目标已存在、目标是目录、远端 SHA 漂移、`.gitattributes` 不作为普通上传目标——全部在写入前拦截。
2. **Git LFS 防护**：检测 `.gitattributes` 中的 `filter=lfs` 规则（支持空格/Tab、大小写与目录前缀通配）；修改必须走“预览 → 人工确认 SHA 与 manifest digest → 确认执行”两阶段，写失败自动回滚原内容。
3. **上传后校验**：逐文件并发核对远端字节数、`is_lfs=False`、正文不是 LFS Pointer，并复查 `.gitattributes`。
4. **Manifest 授权清理**：删除只允许 manifest 中列出的 `path + sha`；digest 不符、仓库不符、越出授权前缀一律拒绝。
5. **本地快照保护**：上传前绑定文件身份（dev/ino/size/mtime/ctime），读取前后二次校验，中途被替换或变成符号链接立即中止。
6. **可审计输出**：人类可读的 TAB 协议保持不变，`--json` 提供机器契约，Token 在所有人类输出、stderr 与 JSON 错误字段中强制脱敏。

## Python SDK

除了 CLI，也可以直接在训练/数据流水线脚本中以库的方式调用：

```python
from aistudio_dataset_guard import GuardClient

guard = GuardClient("Owner/my-dataset", branch="master", workers=4)

# 1. 本地深度体检
findings = guard.check("./processed", deep=True, remote=False)

# 2. 查看增量同步计划
plan = guard.plan_sync("./processed")
print(plan.summary())  # {'add': 2, 'update': 1, 'skip': 10, 'remote_only': 0}

# 3. 增量上传并校验
uploaded = guard.upload("./processed", skip_unchanged=True, verify_after=True)
```

## 退出码

| 退出码 | 含义 |
| :---: | --- |
| `0` | 全部通过 |
| `1` | 远端 API 或本地 IO 失败 |
| `2` | 参数、仓库标识或环境配置错误 |
| `10` | 预检拦截（LFS 风险、目标冲突、需要授权确认） |
| `20` | 上传后远端校验失败（大小不符或发现 LFS Pointer） |
| `30` | 本地快照漂移（上传期间源文件被改动） |
| `40` | Manifest SHA-256 授权校验失败 |

## 旧版兼容

0.1.0 之前的单脚本用法完全保留：所有旧 flag 与 TAB 输出协议不变，`scripts/upload_real_files.py` 现在是转发到同一 CLI 的薄壳。

```bash
aistudio-guard --repo-id <owner>/<dataset-repo> --local-dir ./processed --verify
python scripts/upload_real_files.py --repo-id <owner>/<dataset-repo> --local-dir ./processed --verify
```

## 开发与发布

```bash
pip install -e ".[dev]"
python -m pytest
ruff check src tests
python -m build && twine check dist/*
```

维护者发布步骤：
1. 在 PyPI（及可选 TestPyPI）添加 Trusted Publisher：project `aistudio-dataset-guard`、owner `YOIMIYA66`、repository `aistudio-real-file-upload-skill`、workflow `publish.yml`、environment `pypi`（或 `testpypi`）。
2. 可先在 GitHub Actions 手动触发 `Publish to PyPI`（选 `testpypi`）演练，确认无误后打 `v0.1.0` tag 自动完成校验、PyPI 发布与 GitHub Release 创建。

## License

MIT
