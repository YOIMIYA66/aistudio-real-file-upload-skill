# AI Studio Real File Upload Skill

一个面向飞桨 AI Studio / 星河社区数据集仓库的 Codex skill，用来把本地数据集目录上传成**真实文件**，避免 JSONL、JSON、CSV 被误传成 Git LFS pointer。

## 背景

在 AI Studio 数据集仓库中，`.gitattributes` 可能默认包含类似规则：

```text
*.jsonl filter=lfs diff=lfs merge=lfs -text
*.json filter=lfs diff=lfs merge=lfs -text
*.csv filter=lfs diff=lfs merge=lfs -text
```

这会导致训练文件在仓库里看似存在，但实际内容可能只是 100 多字节的 Git LFS pointer：

```text
version https://git-lfs.github.com/spec/v1
oid sha256:...
size ...
```

对 AI Studio 训练任务来说，这类文件会造成几类问题：

- 训练卡在 `waiting_data`
- `trainDataFiles 指定的文件不存在`
- 文件大小和本地不一致
- 数据集页面能看到文件，但训练端读不到真实 JSONL

本 skill 把一次完整排障经验固化成可复用流程：移除 LFS 规则、用 Git contents API 上传真实内容、严格校验文件大小和 pointer 正文，并同步生成数据集 README。

## 适用场景

- 上传 ERNIE SFT 训练文件，例如 `train.jsonl`
- 上传 PaddlePaddle / AI Studio 数据集仓库
- 修复 `is_lfs:true` 或 LFS pointer 文件
- 修复 Windows 反斜杠路径导致的 `lora\train.jsonl`
- 给数据集仓库补充规范 README
- 排查 `waiting_data` 和 `trainDataFiles 指定的文件不存在`

## 仓库结构

```text
aistudio-real-file-upload-skill/
  SKILL.md
  README.md
  agents/
    openai.yaml
  scripts/
    upload_real_files.py
    test_upload_path_safety.py
    test_upload_real_files.py
    test_upload_write_safety.py
  references/
    dataset_readme_template.md
```

## 快速开始

安装依赖：

```powershell
pip install requests
```

把 AI Studio token 放入当前 shell 环境变量：

```powershell
$env:AISTUDIO_ACCESS_TOKEN = "your_token_here"
```

上传整个目录：

```powershell
$lfsManifest = Join-Path $env:TEMP ("aistudio-lfs-rule-change-{0}.json" -f [guid]::NewGuid().ToString("N"))
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-dir "D:/path/to/processed" `
  --remove-lfs-rules `
  --lfs-rule-manifest $lfsManifest `
  --verify
```

上传单个训练文件：

```powershell
$lfsManifest = Join-Path $env:TEMP ("aistudio-lfs-rule-change-{0}.json" -f [guid]::NewGuid().ToString("N"))
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-file "D:/path/to/train.jsonl" `
  --path-in-repo train.jsonl `
  --remove-lfs-rules `
  --lfs-rule-manifest $lfsManifest `
  --verify
```

如果命令输出 `GITATTRIBUTES_CHANGE`，它只完成预览，不会修改 `.gitattributes` 或上传文件。让用户确认输出中的规则、远端 SHA 和 `LFS_RULE_MANIFEST_SHA256` 后，再使用同一份清单确认：

```powershell
$approvedGitAttributesSha = Read-Host "Approved .gitattributes SHA"
$approvedLfsManifestSha256 = Read-Host "Approved LFS_RULE_MANIFEST_SHA256"
python scripts/upload_real_files.py `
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

确认同时绑定远端 `.gitattributes` SHA、扩展名、删除规则、替换正文和本地清单 digest；任一项变化都会拒绝写入并要求重新预览。

上传默认只创建新文件；覆盖已有文件需要显式使用 `--overwrite-existing`，单文件覆盖还可用 `--expected-remote-sha` 绑定已确认的远端版本。`.gitattributes`（包括子目录中的同名文件）不接受普通上传，必须从上传集合中排除并单独授权配置变更。

添加 `--dry-run` 可检查目标和确认信息，不执行远端上传、配置写入或删除，也不会运行上传后验证。预览仍可能创建命令明确指定的本地 manifest，因此 dry-run 不代表完全不写本地文件。

上传 README：

```powershell
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-file README.md `
  --path-in-repo README.md `
  --verify
```

一次删除整个远端文件夹时，先生成唯一授权清单；预览只记录当时存在的精确路径和 SHA，不会删除，也不会和上传操作混用：

```powershell
$prefixManifest = Join-Path $env:TEMP ("aistudio-prefix-cleanup-{0}.json" -f [guid]::NewGuid().ToString("N"))
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --delete-prefix data/ `
  --delete-prefix-manifest $prefixManifest
```

只有用户明确授权预览中的 path/SHA 集合和 `PREFIX_MANIFEST_SHA256` 后，才确认删除。确认阶段不会重新扫描 prefix 扩大候选集合；中途失败后重试时，已删除项会标记为 `ALREADY_DELETED`，仍存在但 SHA 已变化的对象会拒绝删除：

```powershell
$approvedPrefixManifestSha256 = Read-Host "Approved PREFIX_MANIFEST_SHA256"
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --delete-prefix data/ `
  --confirm-delete `
  --delete-prefix-manifest $prefixManifest `
  --delete-prefix-manifest-sha256 $approvedPrefixManifestSha256
```

检查历史误传的反斜杠路径时，先只预览：

反斜杠清理是独立模式：下面的命令只检查或删除精确的远端反斜杠路径，不会重新上传本地文件。预览会生成一份包含仓库 ID、精确路径和远端 SHA 的唯一授权清单，输出其 SHA-256，并拒绝覆盖已有清单。

```powershell
$manifest = Join-Path $env:TEMP ("aistudio-backslash-cleanup-{0}.json" -f [guid]::NewGuid().ToString("N"))
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-dir "D:/path/to/processed" `
  --delete-backslash-paths `
  --backslash-manifest $manifest
```

只有用户明确授权清单中的具体路径/SHA 和输出的 `MANIFEST_SHA256` 后，才使用该 digest 确认删除。确认阶段不会重新扫描或扩大候选集合；已由上次尝试删除的对象会标记为 `ALREADY_DELETED` 并跳过，仍存在对象的 SHA 变化时会停止：

```powershell
$approvedManifestSha256 = Read-Host "Approved MANIFEST_SHA256"
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --delete-backslash-paths `
  --confirm-delete-backslash-paths `
  --backslash-manifest $manifest `
  --backslash-manifest-sha256 $approvedManifestSha256
```

## 验收标准

脚本 `--verify` 会检查：

- 远端文件大小等于本地文件大小
- `is_lfs` 为 `false`
- 文件正文不是 Git LFS pointer
- `.gitattributes` 不再包含指定扩展名的 LFS 规则
- 仓库路径统一使用 `/`

通过时输出类似：

```text
OK  lora/messages_train.jsonl  local=18426739  remote=18426739  is_lfs=False  pointer=False
OK  .gitattributes has no LFS rules for checked extensions
DONE  16 file(s)  SylvanL/MedRecord-GraphNorm-CN
```

## 经验总结

1. 不要只看文件是否出现在网页文件列表里；要核对大小和 pointer 正文。
2. 不要把 token 写进命令、README、notebook 或 git URL；只放环境变量。
3. Windows 上传路径要转成正斜杠，否则可能出现 `lora\messages_train.jsonl` 这种错误仓库路径。
4. 大 JSONL 不应靠 LFS 绕过上传；训练文件最好作为普通文本文件写入。
5. 如果训练端报文件不存在，优先用根目录短文件名 `train.jsonl` 重新上传和提交。
6. README 应该和数据文件一起上传，说明数据来源、格式、样本数、限制和校验结果。
7. 任何远端删除都先绑定到唯一 manifest 的 path/SHA 集合和 digest，再确认执行；不要在确认阶段重新发现删除目标。
8. `.gitattributes` 修改同样使用唯一 manifest 和 digest，不能只凭远端 SHA 推断用户批准了哪些 LFS 规则。

## README 模板

见 [references/dataset_readme_template.md](references/dataset_readme_template.md)。

## 安全说明

如果数据包含医疗、法律、金融或其他高风险领域内容，README 必须声明用途限制和人工复核要求。模型训练数据不应包含未授权隐私信息。

## 本地测试

在仓库根目录运行：

```powershell
python -B -m unittest discover -s scripts -p "test_upload*.py"
```

测试使用模拟请求验证路径处理、授权清单、覆盖与删除保护、失败重试和 dry-run；不需要真实 token，也不会上传或删除远端数据。
