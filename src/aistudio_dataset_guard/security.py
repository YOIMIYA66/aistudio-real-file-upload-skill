"""Zero-dependency PII and secret scanner/redactor for datasets before upload."""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import models
from .exceptions import UsageError, die

TEXT_SCAN_EXTENSIONS = frozenset(
    {".jsonl", ".json", ".csv", ".tsv", ".txt", ".md", ".yaml", ".yml"}
)

_CN_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_CN_ID_CHECK = "10X98765432"

_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)


def _valid_cn_id(number: str) -> bool:
    """Validate 18-digit China mainland resident ID checksum (ISO 7064 Mod 11-2)."""

    if len(number) != 18 or not number[:17].isdigit():
        return False
    total = sum(int(d) * w for d, w in zip(number[:17], _CN_ID_WEIGHTS))
    return _CN_ID_CHECK[total % 11] == number[17].upper()


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(data)
            handle.flush()
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


@dataclass(frozen=True)
class ScanRule:
    """Compiled detection rule for a secret or PII pattern."""

    rule_id: str
    severity: str
    placeholder: str
    pattern: re.Pattern[str]
    validator: Any = None


DEFAULT_RULES: tuple[ScanRule, ...] = (
    ScanRule(
        rule_id="secret_private_key",
        severity="error",
        placeholder="[REDACTED_PRIVATE_KEY]",
        pattern=re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    ),
    ScanRule(
        rule_id="secret_github_token",
        severity="error",
        placeholder="[REDACTED_GITHUB_TOKEN]",
        pattern=re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    ),
    ScanRule(
        rule_id="secret_aws_access_key",
        severity="error",
        placeholder="[REDACTED_AWS_KEY]",
        pattern=re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    ),
    ScanRule(
        rule_id="secret_google_api_key",
        severity="error",
        placeholder="[REDACTED_GOOGLE_KEY]",
        pattern=re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ),
    ScanRule(
        rule_id="secret_slack_token",
        severity="error",
        placeholder="[REDACTED_SLACK_TOKEN]",
        pattern=re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    ),
    ScanRule(
        rule_id="secret_jwt_token",
        severity="error",
        placeholder="[REDACTED_JWT]",
        pattern=re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    ),
    ScanRule(
        rule_id="secret_openai_or_api_key",
        severity="error",
        placeholder="[REDACTED_API_KEY]",
        pattern=re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b|\bhf_[A-Za-z0-9]{20,}\b"),
    ),
    ScanRule(
        rule_id="pii_email",
        severity="warning",
        placeholder="[REDACTED_EMAIL]",
        pattern=re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    ),
    ScanRule(
        rule_id="pii_cn_phone",
        severity="warning",
        placeholder="[REDACTED_PHONE]",
        pattern=re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    ),
    ScanRule(
        rule_id="pii_cn_id_card",
        severity="error",
        placeholder="[REDACTED_ID_CARD]",
        pattern=re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"),
        validator=_valid_cn_id,
    ),
)


def _mask_preview(raw: str) -> str:
    if len(raw) <= 6:
        return "***"
    return f"{raw[:3]}...{raw[-2:]}"


def _is_empty_or_binary(file_path: Path) -> bool:
    with file_path.open("rb") as handle:
        head = handle.read(8192)
    return (not head) or (b"\x00" in head)


def scan_dataset_files(
    files: list[tuple[Path, str]],
    *,
    redact: bool = False,
    apply: bool = False,
    rules: tuple[ScanRule, ...] = DEFAULT_RULES,
) -> dict[str, Any]:
    """Scan text dataset files for leaked secrets and PII, with optional atomic in-place redaction."""

    findings: list[models.HealthFinding] = []
    counts_by_rule: dict[str, int] = {}
    redacted_files: list[dict[str, Any]] = []

    for local_path, repo_path in files:
        if local_path.suffix.lower() not in TEXT_SCAN_EXTENSIONS:
            continue
        if _is_empty_or_binary(local_path):
            continue

        file_hits = 0
        with local_path.open("r", encoding="utf-8", errors="replace") as handle:
            for line_no, raw_line in enumerate(handle, start=1):
                line = raw_line.rstrip("\r\n")
                for rule in rules:
                    for match in rule.pattern.finditer(line):
                        matched = match.group(0)
                        if rule.validator is not None and not rule.validator(matched):
                            continue
                        file_hits += 1
                        counts_by_rule[rule.rule_id] = counts_by_rule.get(rule.rule_id, 0) + 1
                        findings.append(
                            models.HealthFinding(
                                path=repo_path,
                                severity=rule.severity,
                                code=rule.rule_id,
                                message=(
                                    f"line {line_no}: detected {rule.rule_id} "
                                    f"({_mask_preview(matched)})"
                                ),
                            )
                        )

        if redact and file_hits:
            if apply and local_path.is_symlink():
                die(
                    f"Refusing to redact dataset file through symbolic link: {local_path}",
                    error=UsageError,
                )
            updated_text = local_path.read_bytes().decode("utf-8", errors="replace")
            for rule in rules:
                if rule.rule_id == "secret_private_key":
                    # Wipe full multi-line PEM private key blocks first, then any standalone header
                    updated_text = _PEM_BLOCK_RE.sub(rule.placeholder, updated_text)

                def _repl(m: re.Match[str], r: ScanRule = rule) -> str:
                    val = m.group(0)
                    if r.validator is not None and not r.validator(val):
                        return val
                    return r.placeholder

                updated_text = rule.pattern.sub(_repl, updated_text)
            if apply:
                _atomic_write_bytes(
                    local_path,
                    updated_text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8"),
                )
            redacted_files.append(
                {"path": repo_path, "redactions": file_hits, "applied": apply}
            )

    return {
        "totalFindings": len(findings),
        "countsByRule": counts_by_rule,
        "findings": findings,
        "redactedFiles": redacted_files,
        "applied": bool(redact and apply),
    }
