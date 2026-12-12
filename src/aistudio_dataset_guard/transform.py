"""Zero-dependency ML dataset format converter (CSV/TSV/JSONL/OpenAI/ShareGPT) and deterministic sampler."""

from __future__ import annotations

import csv
import io
import json
import random
from pathlib import Path
from typing import Any

from . import snapshot
from .exceptions import UsageError, die

SUPPORTED_TARGETS = frozenset({"jsonl", "csv", "tsv", "openai", "sharegpt"})


def _read_records(input_path: Path) -> list[dict[str, Any]]:
    suffix = input_path.suffix.lower()
    raw = input_path.read_bytes()
    text = raw.decode("utf-8-sig")
    if suffix == ".jsonl":
        records: list[dict[str, Any]] = []
        for idx, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                die(f"Invalid JSONL at line {idx} of {input_path.name}: {exc}", error=UsageError)
            if not isinstance(obj, dict):
                die(f"Expected JSON object at line {idx} of {input_path.name}.", error=UsageError)
            records.append(obj)
        return records
    if suffix in {".csv", ".tsv"}:
        delimiter = "\t" if suffix == ".tsv" else ","
        reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
        return [dict(row) for row in reader]
    if suffix == ".json":
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            die(f"Invalid JSON in {input_path.name}: {exc}", error=UsageError)
        if not isinstance(parsed, list) or not all(isinstance(x, dict) for x in parsed):
            die(f"JSON input {input_path.name} must be a list of objects.", error=UsageError)
        return list(parsed)
    die(
        f"Unsupported input format: {input_path.name} (supported: .jsonl, .json, .csv, .tsv).",
        error=UsageError,
    )


def _record_to_openai_messages(rec: dict[str, Any]) -> dict[str, Any]:
    if isinstance(rec.get("messages"), list):
        return {"messages": rec["messages"]}
    if isinstance(rec.get("conversations"), list):
        role_map = {"human": "user", "user": "user", "gpt": "assistant", "assistant": "assistant", "system": "system"}
        msgs = [
            {
                "role": role_map.get(str(turn.get("from", "user")).lower(), "user"),
                "content": str(turn.get("value", "")),
            }
            for turn in rec["conversations"]
            if isinstance(turn, dict)
        ]
        return {"messages": msgs}
    # Alpaca / instruction-input-output or prompt-response style
    messages: list[dict[str, str]] = []
    if rec.get("system"):
        messages.append({"role": "system", "content": str(rec["system"])})
    user_parts = [
        str(rec[k])
        for k in ("instruction", "prompt", "question", "input")
        if rec.get(k) not in (None, "")
    ]
    if user_parts:
        messages.append({"role": "user", "content": "\n".join(user_parts)})
    for ans_key in ("output", "response", "answer", "completion"):
        if rec.get(ans_key) not in (None, ""):
            messages.append({"role": "assistant", "content": str(rec[ans_key])})
            break
    return {"messages": messages}


def _record_to_sharegpt(rec: dict[str, Any]) -> dict[str, Any]:
    if isinstance(rec.get("conversations"), list):
        return {"conversations": rec["conversations"]}
    openai_rec = _record_to_openai_messages(rec)
    role_map = {"user": "human", "assistant": "gpt", "system": "system"}
    conv = [
        {
            "from": role_map.get(str(m.get("role", "user")).lower(), "human"),
            "value": str(m.get("content", "")),
        }
        for m in openai_rec["messages"]
        if isinstance(m, dict)
    ]
    return {"conversations": conv}


def convert_dataset_file(
    input_path: Path,
    output_path: Path,
    *,
    target_format: str,
    force: bool = False,
) -> dict[str, Any]:
    """Convert a dataset file between JSONL, CSV, TSV, OpenAI chat JSONL, and ShareGPT JSONL."""

    fmt = target_format.strip().lower()
    if fmt not in SUPPORTED_TARGETS:
        die(
            f"Unsupported target format {target_format!r}. Choose from: {', '.join(sorted(SUPPORTED_TARGETS))}.",
            error=UsageError,
        )
    resolved_in = snapshot.validate_local_upload_file(input_path)
    resolved_out = output_path.resolve()
    if resolved_out.exists() and not force:
        die(
            f"Refusing to overwrite existing file: {resolved_out}. Pass --force to replace it.",
            error=UsageError,
        )
    resolved_out.parent.mkdir(parents=True, exist_ok=True)

    records = _read_records(resolved_in)
    if fmt == "openai":
        out_records = [_record_to_openai_messages(r) for r in records]
        raw_out = ("\n".join(json.dumps(r, ensure_ascii=False) for r in out_records) + ("\n" if out_records else "")).encode("utf-8")
    elif fmt == "sharegpt":
        out_records = [_record_to_sharegpt(r) for r in records]
        raw_out = ("\n".join(json.dumps(r, ensure_ascii=False) for r in out_records) + ("\n" if out_records else "")).encode("utf-8")
    elif fmt == "jsonl":
        raw_out = ("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + ("\n" if records else "")).encode("utf-8")
    else:
        delimiter = "\t" if fmt == "tsv" else ","
        fieldnames: list[str] = []
        seen: set[str] = set()
        for rec in records:
            for k in rec:
                if k not in seen:
                    seen.add(k)
                    fieldnames.append(k)
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fieldnames, delimiter=delimiter, lineterminator="\n")
        if fieldnames:
            writer.writeheader()
            for rec in records:
                flat = {
                    k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
                    for k, v in rec.items()
                }
                writer.writerow(flat)
        raw_out = buf.getvalue().encode("utf-8")

    resolved_out.write_bytes(raw_out)
    return {
        "input": str(resolved_in),
        "output": str(resolved_out),
        "targetFormat": fmt,
        "records": len(records),
        "bytes": len(raw_out),
    }


def sample_dataset_file(
    input_path: Path,
    output_path: Path,
    *,
    n: int | None = None,
    ratio: float | None = None,
    seed: int = 42,
    val_output: Path | None = None,
    val_ratio: float | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Deterministically sample (or train/val split) a .jsonl, .csv, or .tsv file."""

    resolved_in = snapshot.validate_local_upload_file(input_path)
    suffix = resolved_in.suffix.lower()
    if suffix not in {".jsonl", ".csv", ".tsv"}:
        die(
            f"Unsupported format for sample: {resolved_in.name} (supported: .jsonl, .csv, .tsv).",
            error=UsageError,
        )
    if n is not None and n <= 0:
        die("--n must be a positive integer.", error=UsageError)
    if ratio is not None and not (0.0 < ratio <= 1.0):
        die("--ratio must be in (0, 1].", error=UsageError)
    if val_ratio is not None and not (0.0 < val_ratio < 1.0):
        die("--val-ratio must be in (0, 1).", error=UsageError)
    if n is None and ratio is None and val_ratio is None:
        die("Provide --n, --ratio, or --val-ratio.", error=UsageError)

    resolved_out = output_path.resolve()
    if resolved_out.exists() and not force:
        die(f"Refusing to overwrite existing file: {resolved_out}. Pass --force.", error=UsageError)
    resolved_out.parent.mkdir(parents=True, exist_ok=True)

    is_tabular = suffix in {".csv", ".tsv"}
    raw_lines = resolved_in.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n").splitlines()
    header: bytes | None = None
    data_lines: list[bytes] = []
    for idx, line in enumerate(raw_lines):
        if idx == 0 and is_tabular:
            header = line
            continue
        if line.strip():
            data_lines.append(line)

    rng = random.Random(seed)
    indices = list(range(len(data_lines)))
    rng.shuffle(indices)

    val_written = 0
    val_path_str: str | None = None
    if val_ratio is not None:
        val_count = max(1, int(round(len(data_lines) * val_ratio))) if len(data_lines) > 1 else 0
        val_idx = set(indices[:val_count])
        train_lines = [data_lines[i] for i in range(len(data_lines)) if i not in val_idx]
        val_lines = [data_lines[i] for i in range(len(data_lines)) if i in val_idx]
        resolved_val = (
            val_output.resolve()
            if val_output is not None
            else resolved_out.with_name(f"{resolved_out.stem}_val{suffix}")
        )
        if resolved_val.exists() and not force:
            die(f"Refusing to overwrite existing val file: {resolved_val}. Pass --force.", error=UsageError)
        val_payload = (([header] if header is not None else []) + val_lines)
        resolved_val.write_bytes(b"\n".join(val_payload) + (b"\n" if val_payload else b""))
        val_written = len(val_lines)
        val_path_str = str(resolved_val)
        selected_lines = train_lines
    else:
        target_k = n if n is not None else max(1, int(round(len(data_lines) * (ratio or 1.0))))
        target_k = min(target_k, len(data_lines))
        chosen = sorted(indices[:target_k])
        selected_lines = [data_lines[i] for i in chosen]

    out_payload = (([header] if header is not None else []) + selected_lines)
    resolved_out.write_bytes(b"\n".join(out_payload) + (b"\n" if out_payload else b""))
    return {
        "input": str(resolved_in),
        "output": str(resolved_out),
        "totalRecords": len(data_lines),
        "writtenRecords": len(selected_lines),
        "valOutput": val_path_str,
        "valRecords": val_written,
        "seed": seed,
    }
