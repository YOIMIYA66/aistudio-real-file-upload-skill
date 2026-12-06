# AI Studio Real File Upload Skill

**Codex Skill：将本地训练数据作为真实文件上传至飞桨 AI Studio / 星河社区数据集仓库，彻底避免 JSONL / JSON / CSV 被误传成 Git LFS pointer。**

[![Codex Skill](https://img.shields.io/badge/Codex-Skill-1f232b?style=flat-square)](SKILL.md)
[![Baidu AI Studio](https://img.shields.io/badge/Platform-Baidu%20AI%20Studio-0078D4?style=flat-square)](#tldr--快速开始)
[![Verified Real Files](https://img.shields.io/badge/Guard-No%20LFS%20Pointer%20%C2%B7%20SHA--256%20Manifest-059669?style=flat-square)](#验收标准)

> 核心规则与触发边界定义见 [`SKILL.md`](SKILL.md)，数据集说明模板见 [`references/dataset_readme_template.md`](references/dataset_readme_template.md)。

---

## TL;DR & 快速开始

### 一键复制给 AI 自动安装

直接复制以下提示词发给 **Codex / Claude Code / Antigravity / Cursor / Qoder CLI**，即可自动安装 Skill、依赖并运行离线单测：

```text
请帮我在本机安装并验证 Codex Skill YOIMIYA66/aistudio-real-file-upload-skill：

1. 将 `https://github.com/YOIMIYA66/aistudio-real-file-upload-skill.git` 克隆到 Codex Skills 目录：
   - Windows：`"$env:USERPROFILE\.codex\skills\aistudio-real-file-upload-skill"`
   - macOS / Linux：`~/.codex/skills/aistudio-real-file-upload-skill`
   （如果目录已存在，先询问我是更新还是跳过。）
2. 检查并安装唯一运行依赖 `requests`（`pip install requests`）。
3. 在该目录运行离线单元测试：`python -B -m unittest discover -s scripts -p "test_upload*.py"`，确认全部通过。
4. 安全边界：所有测试均为本地离线模拟，绝不索取或写入我的 `AISTUDIO_ACCESS_TOKEN`，也不要对远端仓库执行任何上传或删除操作；完成后提醒我使用时仅通过环境变量设置 `AISTUDIO_ACCESS_TOKEN`。
```

### 1. 安装 Skill 与依赖

```powershell
git clone https://github.com/YOIMIYA66/aistudio-real-file-upload-skill.git "$env:USERPROFILE\.codex\skills\aistudio-real-file-upload-skill"
pip install requests
$env:AISTUDIO_ACCESS_TOKEN = "your_token_here"   # 仅放环境变量，切勿写入脚本或 README
```

### 2. 上传目录或单文件并校验

```powershell
# 上传整个目录（自动检查 .gitattributes LFS 规则并执行上传后校验）
$lfsManifest = Join-Path $env:TEMP ("aistudio-lfs-rule-change-{0}.json" -f [guid]::NewGuid().ToString("N"))
python scripts/upload_real_files.py `
  --repo-id <owner>/<dataset-repo> `
  --local-dir "D:/path/to/processed" `
  --remove-lfs-rules `
  --lfs-rule-manifest $lfsManifest `
  --verify

# 上传单个训练文件或 README
python scripts/upload_real_files.py `
  --repo-id <owner>/<dataset-repo> `
  --local-file "D:/path/to/train.jsonl" `
  --path-in-repo train.jsonl `
  --remove-lfs-rules `
  --lfs-rule-manifest $lfsManifest `
  --verify
```

> 默认仅创建新文件；覆盖远端已有文件需显式传 `--overwrite-existing`（单文件可用 `--expected-remote-sha` 锁定版本）。添加 `--dry-run` 仅预览目标与确认清单，不执行远端写入。

### 3. `.gitattributes` 两阶段确认

若命令输出 `GITATTRIBUTES_CHANGE`，表示仅完成预览且尚未写入。人工核对规则、远端 SHA 与 `LFS_RULE_MANIFEST_SHA256` 后，使用同一份清单确认提交：

```powershell
$approvedGitAttributesSha = Read-Host "Approved .gitattributes SHA"
$approvedLfsManifestSha256 = Read-Host "Approved LFS_RULE_MANIFEST_SHA256"
python scripts/upload_real_files.py `
  --repo-id <owner>/<dataset-repo> `
  --local-file "D:/path/to/train.jsonl" `
  --path-in-repo train.jsonl `
  --remove-lfs-rules `
  --confirm-lfs-rule-change `
  --expected-gitattributes-sha $approvedGitAttributesSha `
  --lfs-rule-manifest $lfsManifest `
  --lfs-rule-manifest-sha256 $approvedLfsManifestSha256 `
  --verify
```

---

## 验收标准

`--verify` 会逐项验证以下 5 条硬指标：

| 检查项 | 预期结果 |
| :--- | :--- |
| 远端文件字节数 | 严格等于本地文件大小 |
| `is_lfs` 标记 | `False` |
| 文件正文首行 | 非 `version https://git-lfs.github.com/spec/v1` pointer |
| `.gitattributes` | 不再包含目标扩展名的 LFS 过滤规则 |
| 仓库路径格式 | 统一使用 `/` 正斜杠（杜绝 Windows `\` 路径） |

```text
OK  lora/messages_train.jsonl  local=18426739  remote=18426739  is_lfs=False  pointer=False
OK  .gitattributes has no LFS rules for checked extensions
DONE  16 file(s)  <owner>/<dataset-repo>
```

---

## 远端清理与两阶段安全删除

<details>
<summary><strong>展开查看远端目录删除（<code>--delete-prefix</code>）与反斜杠历史路径清理</strong></summary>

所有远端删除均采用 **「生成唯一授权清单 + 输出 SHA-256 → 人工确认 digest 后执行」** 两阶段机制，确认阶段不会重新扫描扩大删除范围：

### 删除整个远端目录前缀
```powershell
# 1. 仅预览并生成 manifest
$prefixManifest = Join-Path $env:TEMP ("aistudio-prefix-cleanup-{0}.json" -f [guid]::NewGuid().ToString("N"))
python scripts/upload_real_files.py --repo-id <owner>/<dataset-repo> --delete-prefix data/ --delete-prefix-manifest $prefixManifest

# 2. 人工确认 PREFIX_MANIFEST_SHA256 后执行
$approvedPrefixManifestSha256 = Read-Host "Approved PREFIX_MANIFEST_SHA256"
python scripts/upload_real_files.py --repo-id <owner>/<dataset-repo> --delete-prefix data/ --confirm-delete --delete-prefix-manifest $prefixManifest --delete-prefix-manifest-sha256 $approvedPrefixManifestSha256
```

### 清理历史误传的 Windows 反斜杠路径
```powershell
# 1. 仅预览精确反斜杠路径
$manifest = Join-Path $env:TEMP ("aistudio-backslash-cleanup-{0}.json" -f [guid]::NewGuid().ToString("N"))
python scripts/upload_real_files.py --repo-id <owner>/<dataset-repo> --local-dir "D:/path/to/processed" --delete-backslash-paths --backslash-manifest $manifest

# 2. 人工确认 MANIFEST_SHA256 后执行
$approvedManifestSha256 = Read-Host "Approved MANIFEST_SHA256"
python scripts/upload_real_files.py --repo-id <owner>/<dataset-repo> --local-dir "D:/path/to/processed" --delete-backslash-paths --confirm-delete-backslash-paths --backslash-manifest $manifest --backslash-manifest-sha256 $approvedManifestSha256
```

</details>

<details>
<summary><strong>展开查看背景原因（LFS pointer 陷阱）、8 条排障经验与合规提醒</strong></summary>

### 为什么训练会卡在 `waiting_data` 或报文件不存在？
AI Studio 数据集仓库的默认 `.gitattributes` 可能对 `*.jsonl` / `*.json` / `*.csv` 开启 `filter=lfs`，导致网页列表能看到文件名，但实际内容只有 100 多字节的 Git LFS pointer，从而触发 `waiting_data`、`trainDataFiles 指定的文件不存在` 或文件大小不匹配。

### 关键经验总结
1. 不要只看网页列表是否存在文件，必须核对字节数、`is_lfs` 与正文是否为 pointer。
2. 切勿把 Token 写入命令行历史、README、Notebook 或 Git URL，仅通过环境变量注入。
3. Windows 上传路径须强制转为正斜杠 `/`，防止生成 `lora\train.jsonl` 异常路径。
4. 训练用大 JSONL 直接以普通文件写入，不要靠 LFS 绕过；遇路径问题可优先传根目录短文件名 `train.jsonl`。
5. 数据集 README 应随数据同步上传（模板见 [`references/dataset_readme_template.md`](references/dataset_readme_template.md)）；涉及医疗、法律、金融等高风险数据时须声明用途限制、人工复核要求且不含未授权隐私。
6. 任何 `.gitattributes` 改写或远端删除均须绑定唯一 manifest 与 digest，禁止确认阶段重新扫描目标。

</details>

---

## 仓库结构与本地测试

```text
aistudio-real-file-upload-skill/
├── SKILL.md                                # Skill 权威指令
├── agents/openai.yaml                      # Skill 元信息
├── references/dataset_readme_template.md   # 数据集 README 模板
└── scripts/
    ├── upload_real_files.py                # 真实文件上传、LFS 清理与校验主脚本
    └── test_upload_*.py                    # 5 组离线单元测试（路径/写入/并发/安全校验）
```

```powershell
python -B -m unittest discover -s scripts -p "test_upload*.py"
```

> 单元测试全部基于模拟请求，无需真实 Token，不会向远端上传或删除任何数据。
