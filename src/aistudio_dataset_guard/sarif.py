"""SARIF 2.1.0 report generation for GitHub Code Scanning and CI security/quality gates."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import __version__, models
from .exceptions import UsageError, die

SARIF_SCHEMA = (
    "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/main/sarif-2.1/schema/sarif-schema-2.1.0.json"
)


def build_sarif_report(
    findings: list[models.HealthFinding],
    *,
    tool_version: str | None = None,
) -> dict[str, Any]:
    """Convert ``HealthFinding`` items into a standard SARIF 2.1.0 document."""

    rules_by_id: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []

    for item in findings:
        rule_id = item.code or "dataset_guard_finding"
        level = "warning" if item.severity == "warning" else "error"
        if rule_id not in rules_by_id:
            rules_by_id[rule_id] = {
                "id": rule_id,
                "name": rule_id,
                "shortDescription": {"text": f"AI Studio Dataset Guard: {rule_id}"},
                "defaultConfiguration": {"level": level},
            }
        results.append(
            {
                "ruleId": rule_id,
                "level": level,
                "message": {"text": item.message},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": item.path},
                        }
                    }
                ],
            }
        )

    return {
        "$schema": SARIF_SCHEMA,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "aistudio-dataset-guard",
                        "version": tool_version or __version__,
                        "informationUri": "https://github.com/YOIMIYA66/aistudio-real-file-upload-skill",
                        "rules": list(rules_by_id.values()),
                    }
                },
                "results": results,
            }
        ],
    }


def write_sarif_report(output_path: Path, report: dict[str, Any]) -> Path:
    """Write a SARIF 2.1.0 JSON report to ``output_path``."""

    resolved = output_path.resolve()
    if not resolved.parent.is_dir():
        die(f"SARIF output parent directory not found: {resolved.parent}", error=UsageError)
    raw = (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    resolved.write_bytes(raw)
    return resolved
