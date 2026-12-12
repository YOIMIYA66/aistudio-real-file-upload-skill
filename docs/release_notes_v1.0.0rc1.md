# `aistudio-dataset-guard` v1.0.0rc1 Release Notes

> Release Candidate 1 — 面向百度 AI Studio 数据集仓库的安全优先 CLI 与 Python SDK（零额外运行时依赖，仅依赖 `requests`）。

## 安装 / Install

```bash
pip install --pre aistudio-dataset-guard==1.0.0rc1
```

## 核心亮点 / Highlights

- **22 个全链路子命令**：覆盖初始化（`init`）、就绪度审计与 HTML/SARIF 报告（`audit`）、声明式准备流水线（`pipeline`）、深度预检（`check`）、密钥/PII 扫描脱敏（`scan`）、ML 语料画像（`stats`）、自动修复与分片（`fix` / `split`）、语料过滤/格式转换/确定性采样（`filter` / `convert` / `sample`）、安全快照上传/校验/增量同步/拉取/对比/清单清理（`upload` / `verify` / `sync` / `pull` / `diff` / `ls` / `clean`）、密码学锁文件与 Dataset Card（`lock` / `init-card` / `doctor` / `completion`）。
- **O(1) 内存流式哈希与偏移量索引并发上传**：`lock` / `receipt` / `sync` / `diff` 全面采用单遍流式双哈希（SHA-256 + Git Blob SHA-1，支持多线程加速）；`upload` 与 `sync` 及 `GuardClient` SDK 均基于私有 `SpooledTemporaryFile` 原子快照 + 偏移量按需读取，彻底消除 TOCTOU 竞态与大数据集内存峰值。
- **分布式级网络韧性与同源凭证隔离**：
  - 跨线程共享 `_RateLimitGate` 429 限流协同门控 + 有界抖动退避 + 连接/读取超时拆分（15s 快速建连失败）+ RFC 7231 `Retry-After`（含 `nan`/`inf` 防护）+ 目录环路防递归保护。
  - `pull` 仅在严格同源 URL 时附带 `Authorization` 头，第三方 CDN/签名下载链接零凭证泄露，并采用冲突无关原子临时文件落盘与逐级符号链接拦截。
- **端到端安全边界与崩溃级原子落盘**：
  - 10 条内置密钥/PII 规则（含完整多行 PEM 私钥块整块清除、GitHub/AWS/Google/Slack/JWT/OpenAI/Anthropic/HF 密钥、邮箱、手机号、校验和认证身份证号），纯扫描 O(1) 内存流式执行。
  - 清单 `hmac.compare_digest()` 恒定时间校验 + 16 MiB DoS 上限 + 冲突感知的 `.gitattributes` 安全回滚（HTTP 409/422 不误覆写并发提交）。
  - `lock`、断点续传状态、`fix`、`scan --redact`、`filter`（支持安全原地 `--force`）、`convert`、`sample`、`pull` 全面采用同目录临时文件 + `os.replace()` 原子替换并拒绝符号链接。
- **Policy-as-Code 质量门禁 & 结构化 `--json`**：`.aistudio-guard.toml` 支持 `fail_on_warning`、`min_audit_score`、`upload_workers`；分析型命令输出机器可读 `data` 字段并 100% 兼容旧版单脚本参数、TAB 协议与确定性退出码（`0 / 1 / 2 / 10 / 20 / 30 / 40`）。

## 质量基线 / Quality Baseline

- **211 passed, 2 skipped, 34 subtests passed**（本地离线测试套件）
- **91%** 总体代码覆盖率、`ruff` 0 告警、`mypy --strict` 26/26 源文件 0 错误

## 线上实测验证 / Live Verification Before `v1.0.0` GA

```bash
AISTUDIO_LIVE_TEST=1 AISTUDIO_ACCESS_TOKEN="your_token" AISTUDIO_LIVE_REPO_ID="Owner/repo" \
  pytest -m live -v
```
