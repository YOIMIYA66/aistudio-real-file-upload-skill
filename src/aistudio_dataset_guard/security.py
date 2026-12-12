"""Zero-dependency PII and secret scanner/redactor for datasets before upload."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import models

TEXT_SCAN_EXTENSIONS = frozenset(
    {".jsonl", ".json", ".csv", ".tsv", ".txt", ".md", ".yaml", ".yml"}
)

_CN_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_CN_ID_CHECK = "10X98765432"


def _valid_cn_id(number: str) -> bool:
    """Validate 18-digit China mainland resident ID checksum (ISO 7064 Mod 11-2)."""

    if len(number) != 18 or not number[:17].isdigit():
        return False
    total = sum(int(d) * w for d, w in zip(number[:17], _CN_ID_WEIGHTS))
    return _CN_ID_CHECK[total % 11] == number[17].upper()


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
        rule_id="secret_openai_or_api_key",
        severity="error",
        placeholder="[REDACTED_API_KEY]",
        pattern=re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b|\bhf_[A-Za-z0-9]{20,}\b"),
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


def scan_dataset_files(
    files: list[tuple[Path, str]],
    *,
    redact: bool = False,
    apply: bool = False,
    rules: tuple[ScanRule, ...] = DEFAULT_RULES,
) -> dict[str, Any]:
    """Scan text dataset files for leaked secrets and PII, with optional in-place redaction."""

    findings: list[models.HealthFinding] = []
    counts_by_rule: dict[str, int] = {}
    redacted_files: list[dict[str, Any]] = []

    for local_path, repo_path in files:
        if local_path.suffix.lower() not in TEXT_SCAN_EXTENSIONS:
            continue
        raw_bytes = local_path.read_bytes()
        if not raw_bytes or b"\x00" in raw_bytes[:8192]:
            continue
        text = raw_bytes.decode("utf-8", errors="replace")
        file_hits = 0
        updated_text = text

        for line_no, line in enumerate(text.splitlines(), start=1):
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
            for rule in rules:
                def _repl(m: re.Match[str], r: ScanRule = rule) -> str:
                    val = m.group(0)
                    if r.validator is not None and not r.validator(val):
                        return val
                    return r.placeholder

                updated_text = rule.pattern.sub(_repl, updated_text)
            if apply:
                local_path.write_bytes(
                    updated_text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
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
