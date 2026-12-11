# AI Studio Dataset Guard

[![Codex Skill](docs/assets/badges/codex-skill.svg)](SKILL.md)
[![Baidu AI Studio](docs/assets/badges/platform-baidu-ai-studio.svg)](#快速开始)
[![Verified Real Files](docs/assets/badges/guard-no-lfs-pointer-sha-256-manifest.svg)](#六项安全能力)

**给飞桨 AI Studio / 星河社区数据集仓库用的"安全上传守卫"：上传前预检、Git LFS 防护、上传后远端校验、Manifest SHA-256 授权清理、本地快照保护。**

`aistudio-sdk` 解决"怎么上传"，本项目解决"**绝不静默上传坏文件或 LFS Pointer，绝不无授权删除远端数据**"。

## 为什么不是官方 `aistudio-sdk`

| 能力 | `aistudio-sdk` | `aistudio-dataset-guard` |
| :--- | :---: | :---: |
| 基础数据集上传 | ✅ | ✅ |
| Git LFS 规则检测与受控修改（含失败回滚） | ❌ | ✅ |
| 上传前远端目标冲突预检 | ❌ | ✅ |
| 上传后远端大小与 LFS Pointer 校验 | ❌ | ✅ |
| 本地文件身份绑定与内容快照保护 | ❌ | ✅ |
| Manifest SHA-256 授权的远端清理（默认只校验） | ❌ | ✅ |
| Agent / CI 友好的 `--json` 输出与确定性退出码 | ❌ | ✅ |

## 安装

```powershell
pipx install aistudio-dataset-guard      # 推荐：隔离环境
# 或
pip install aistudio-dataset-guard
```

安装后得到两个等价命令：`aistudio-dataset-guard`（主）与 `aistudio-guard`（短别名），也可以 `python -m aistudio_dataset_guard`。

唯一运行依赖是 `requests`。Token 只通过环境变量注入，切勿写入脚本、README 或 Git URL：

```powershell
$env:AISTUDIO_ACCESS_TOKEN = "your_token_here"
```

## 快速开始

```powershell
# 1. 纯只读预检：本地疑似 Pointer、远端 LFS 规则、远端目标冲突
aistudio-guard check "D:/path/to/processed" --repo-id <owner>/<dataset-repo>

# 2. 受保护上传闭环：预检 → 快照锁定 → 上传 → 远端复核
aistudio-guard upload "D:/path/to/processed" --repo-id <owner>/<dataset-repo> --verify

# 3. 事后独立审计（不上传，只核对远端）
aistudio-guard verify "D:/path/to/processed" --repo-id <owner>/<dataset-repo>

# 4. 环境自检
aistudio-guard doctor
```

任何子命令都可以加 `--json`：此时 **stdout 只有一份 JSON 文档**，进度与诊断全部走 stderr。

```json
{
  "artifacts": ["C:/temp/aistudio-prefix-cleanup-xxxx.json"],
  "category": null,
  "code": 0,
  "digests": ["9f2c…"],
  "errors": [],
  "events": [{ "event": "CHECK_OK", "fields": { "values": ["no findings"] } }],
  "status": "ok",
  "tool": "aistudio-dataset-guard",
  "version": "0.1.0"
}
```

## 六项安全能力

1. **上传前预检**：目标已存在、目标是目录、远端 SHA 漂移、`.gitattributes` 不作为普通上传目标——全部在写入前拦截。
2. **Git LFS 防护**：检测 `.gitattributes` 中的 `filter=lfs` 规则；修改必须走"预览 → 人工确认 SHA 与 manifest digest → 确认执行"两阶段，写失败自动回滚原内容。
3. **上传后校验**：逐文件核对远端字节数、`is_lfs=False`、正文不是 LFS Pointer，并复查 `.gitattributes`。
4. **Manifest 授权清理**：删除只允许 manifest 中列出的 `path + sha`；digest 不符、仓库不符、越出授权前缀一律拒绝。
5. **本地快照保护**：上传前绑定文件身份（dev/ino/size/mtime/ctime），读取前后二次校验，中途被替换或变成符号链接立即中止。
6. **可审计输出**：人类可读的 TAB 协议保持不变，`--json` 提供机器契约，Token 在所有输出中强制脱敏。

## 子命令

| 子命令 | 作用 | 写远端 |
| --- | --- | :---: |
| `check <path>` | 只读预检（本地 Pointer、远端 LFS 规则、目标冲突） | 否 |
| `upload <path>` | 预检 → 快照 → 上传 → 校验，支持 `--dry-run` | 是 |
| `verify <path>` | 事后审计远端大小与 Pointer 状态 | 否 |
| `clean` | 按 manifest 预览 / 校验 / `--apply` 删除 | 仅 `--apply` |
| `doctor` | 解释器、依赖、Token、端点连通性自检 | 否 |

### 受控清理两阶段

```powershell
# 1. 预览并生成 manifest（不删除任何东西）
aistudio-guard clean --repo-id <owner>/<dataset-repo> --prefix data/ --manifest $prefixManifest

# 2. 人工核对清单与 PREFIX_MANIFEST_SHA256 后执行
aistudio-guard clean --repo-id <owner>/<dataset-repo> --prefix data/ --manifest $prefixManifest `
  --manifest-sha256 $approvedDigest --apply
```

不传 `--apply` 时只做校验（`dry_run`），远端不会被改动。历史误传的 Windows 反斜杠路径用 `--backslash` 模式清理。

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

```powershell
aistudio-guard --repo-id <owner>/<dataset-repo> --local-dir "D:/path/to/processed" --verify
python scripts/upload_real_files.py --repo-id <owner>/<dataset-repo> --local-dir "D:/path/to/processed" --verify
```

## 仓库结构

```text
aistudio-dataset-guard/
├── src/aistudio_dataset_guard/
│   ├── cli.py          # 子命令路由 + 旧版 flag 模式 + 退出码映射
│   ├── client.py       # AI Studio contents API（只对幂等 GET 重试）
│   ├── paths.py        # 仓库标识与路径校验
│   ├── snapshot.py     # 本地源身份绑定与读取期漂移保护
│   ├── lfs.py          # Pointer 识别、受控 .gitattributes 修改与回滚
│   ├── manifest.py     # Manifest 生成、digest 绑定与校验
│   ├── verifier.py     # 远端目标预检与上传后校验
│   ├── cleanup.py      # 前缀 / 反斜杠路径的授权清理
│   ├── reporters.py    # 人类协议、JSON 契约与脱敏
│   ├── models.py       # 结构化报告
│   ├── config.py       # 环境变量与 Token
│   └── exceptions.py   # 分层异常与退出码
├── tests/              # 离线测试（无网络、无 Token）
├── scripts/upload_real_files.py   # 旧入口兼容壳
├── SKILL.md            # Codex / Agent Skill 指令
└── references/dataset_readme_template.md
```

## 开发

```powershell
pip install -e ".[dev]"
python -m pytest
ruff check src tests
python -m build
```

测试全部离线（模拟请求），不需要真实 Token，也不会向远端上传或删除任何数据。

## 发布（维护者）

1. 在 PyPI 添加 Trusted Publisher：project `aistudio-dataset-guard`、owner `YOIMIYA66`、repository、workflow `publish.yml`、environment `pypi`。
2. 打 tag 触发 `.github/workflows/publish.yml`（OIDC，无需 API Token）。

## License

MIT
