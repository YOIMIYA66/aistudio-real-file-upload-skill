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
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-dir "D:/path/to/processed" `
  --remove-lfs-rules `
  --verify `
  --delete-backslash-paths
```

上传单个训练文件：

```powershell
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-file "D:/path/to/train.jsonl" `
  --path-in-repo train.jsonl `
  --remove-lfs-rules `
  --verify
```

上传 README：

```powershell
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --local-file README.md `
  --path-in-repo README.md `
  --verify
```

一次删除整个远端文件夹，先预览：

```powershell
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --delete-prefix data/ `
  --dry-run
```

确认无误后再真正删除：

```powershell
python scripts/upload_real_files.py `
  --repo-id SylvanL/MedRecord-GraphNorm-CN `
  --delete-prefix data/ `
  --confirm-delete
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

## README 模板

见 [references/dataset_readme_template.md](references/dataset_readme_template.md)。

## 安全说明

如果数据包含医疗、法律、金融或其他高风险领域内容，README 必须声明用途限制和人工复核要求。模型训练数据不应包含未授权隐私信息。
