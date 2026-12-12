# `aistudio-dataset-guard` v1.0.0rc1 Release Notes

> Release Candidate 1 — 面向百度 AI Studio 数据集仓库的安全优先 CLI 与 Python SDK（零额外运行时依赖，仅依赖 `requests`）。

## 安装 / Install

```bash
pip install --pre aistudio-dataset-guard==1.0.0rc1
```

## 核心亮点 / Highlights

- **22 个全链路子命令**：覆盖初始化（`init`）、就绪度审计与 HTML/SARIF 报告（`audit`）、声明式准备流水线（`pipeline`）、深度预检（`check`）、密钥/PII 扫描脱敏（`scan`）、ML 语料画像（`stats`）、自动修复与分片（`fix` / `split`）、语料过滤/格式转换/确定性采样（`filter` / `convert` / `sample`）、安全快照上传/校验/增量同步/拉取/对比/清单清理（`upload` / `verify` / `sync` / `pull` / `diff` / `ls` / `clean`）、密码学锁文件与 Dataset Card（`lock` / `init-card` / `doctor` / `completion`）。
- **O(1) 内存流式哈希与偏移量索引并发上传**：`lock` / `receipt` 单遍流式同时计算 SHA-256 与 Git Blob SHA-1（支持多线程加速）；`--upload-workers` 与 `GuardClient.upload()` 均基于私有 `SpooledTemporaryFile` 偏移量按需读取，避免大数据集并发上传时的内存峰值飙升。
- **Policy-as-Code 质量门禁**：在 `.aistudio-guard.toml` 中直接声明 `fail_on_warning`、`min_audit_score`、`upload_workers`，CI 与本地共享同一套数据集准入红线。
- **结构化 `--json` 数据契约**：分析型命令在保留兼容 `events` 的同时输出机器可读 `data` 字段，方便 Agent 与 CI 零解析接入。
- **100% 向后兼容**：旧版单脚本参数、TAB 输出协议、确定性退出码（`0 / 1 / 2 / 10 / 20 / 30 / 40`）与 `scripts/upload_real_files.py` 入口完全保留。

## 线上实测验证 / Live Verification Before `v1.0.0` GA

```bash
AISTUDIO_LIVE_TEST=1 AISTUDIO_ACCESS_TOKEN="your_token" AISTUDIO_LIVE_REPO_ID="Owner/repo" \
  pytest -m live -v
```
