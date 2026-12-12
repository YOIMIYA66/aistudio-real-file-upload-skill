"""Wave 6 tests: secret/PII scan & redaction, format conversion, and deterministic sampling."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aistudio_dataset_guard import GuardClient, cli, transform
from aistudio_dataset_guard.exceptions import PreflightError, UsageError


def test_scan_detects_secrets_and_pii_and_redacts_in_place(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ds = tmp_path / "ds"
    ds.mkdir()
    # Construct synthetic test values dynamically so scanners don't treat test source as live creds
    fake_openai = "sk-" + "a1b2c3d4e5f6g7h8i9j0k1l2"
    fake_email = "alice@example.com"
    fake_phone = "13812345678"
    # Valid checksum synthetic CN ID: 11010519491231002X
    fake_cn_id = "11010519491231002X"
    invalid_18digit = "110105194912310021"  # bad checksum -> must NOT trigger pii_cn_id_card

    f = ds / "corpus.jsonl"
    f.write_bytes(
        (
            f'{{"text": "key={fake_openai} mail={fake_email} tel={fake_phone} '
            f'id={fake_cn_id} order={invalid_18digit}"}}\n'
        ).encode()
    )
    sarif_file = tmp_path / "scan.sarif"

    # Scan fails with PreflightError (10) and writes SARIF 2.1.0 without leaking raw secret
    with pytest.raises(SystemExit) as exc:
        cli.main(["scan", str(ds), "--sarif", str(sarif_file), "--format", "table"])
    assert exc.value.code == PreflightError.exit_code
    out = capsys.readouterr().out
    assert "secret_openai_or_api_key" in out
    assert "pii_email" in out
    assert "pii_cn_phone" in out
    assert "pii_cn_id_card" in out
    assert fake_openai not in out
    sarif_doc = json.loads(sarif_file.read_text(encoding="utf-8"))
    assert sarif_doc["version"] == "2.1.0"
    assert len(sarif_doc["runs"][0]["results"]) == 4

    # Redact with --apply cleans file and exits 0
    cli.main(["scan", str(ds), "--redact", "--apply"])
    cleaned = f.read_text(encoding="utf-8")
    assert "[REDACTED_API_KEY]" in cleaned
    assert "[REDACTED_EMAIL]" in cleaned
    assert "[REDACTED_PHONE]" in cleaned
    assert "[REDACTED_ID_CARD]" in cleaned
    assert invalid_18digit in cleaned  # invalid checksum ID left untouched

    # Re-scanning cleaned directory passes cleanly
    capsys.readouterr()
    cli.main(["scan", str(ds)])
    assert "SCAN_OK\tclean" in capsys.readouterr().out

    # --apply without --redact is rejected
    with pytest.raises(SystemExit) as exc2:
        cli.main(["scan", str(ds), "--apply"])
    assert exc2.value.code == UsageError.exit_code


def test_convert_csv_alpaca_openai_sharegpt_roundtrip(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    alpaca_csv = tmp_path / "alpaca.csv"
    alpaca_csv.write_bytes(b"instruction,output\nSay hi,Hello!\n2+2?,4\n")

    openai_out = tmp_path / "openai.jsonl"
    cli.main(["convert", str(alpaca_csv), "--output", str(openai_out), "--to", "openai"])
    assert "CONVERT_OK" in capsys.readouterr().out
    rows = [json.loads(line) for line in openai_out.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["messages"] == [
        {"role": "user", "content": "Say hi"},
        {"role": "assistant", "content": "Hello!"},
    ]

    sharegpt_out = tmp_path / "sharegpt.jsonl"
    res = GuardClient.convert(openai_out, sharegpt_out, target_format="sharegpt")
    assert res["records"] == 2
    sg_rows = [json.loads(line) for line in sharegpt_out.read_text(encoding="utf-8").splitlines()]
    assert sg_rows[1]["conversations"] == [
        {"from": "human", "value": "2+2?"},
        {"from": "gpt", "value": "4"},
    ]

    # ShareGPT -> OpenAI -> TSV
    back_openai = tmp_path / "back_openai.jsonl"
    GuardClient.convert(sharegpt_out, back_openai, target_format="openai")
    tsv_out = tmp_path / "out.tsv"
    GuardClient.convert(alpaca_csv, tsv_out, target_format="tsv")
    assert "instruction\toutput" in tsv_out.read_text(encoding="utf-8")

    # Refuses overwrite without --force
    with pytest.raises(UsageError):
        transform.convert_dataset_file(alpaca_csv, tsv_out, target_format="tsv", force=False)


def test_sample_deterministic_and_train_val_split(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "full.csv"
    lines = ["id,text"] + [f"{i},row_{i}" for i in range(1, 21)]
    src.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))

    out1 = tmp_path / "s1.csv"
    out2 = tmp_path / "s2.csv"
    cli.main(["sample", str(src), "--output", str(out1), "--n", "5", "--seed", "123"])
    cli.main(["sample", str(src), "--output", str(out2), "--n", "5", "--seed", "123"])
    assert out1.read_bytes() == out2.read_bytes()
    assert len(out1.read_text(encoding="utf-8").splitlines()) == 6  # header + 5 rows

    # Train/val split via CLI + SDK
    train_out = tmp_path / "train.csv"
    val_out = tmp_path / "val.csv"
    res = GuardClient.sample(src, train_out, val_ratio=0.2, val_output=val_out, seed=7)
    assert res["writtenRecords"] == 16
    assert res["valRecords"] == 4
    assert train_out.read_text(encoding="utf-8").splitlines()[0] == "id,text"
    assert val_out.read_text(encoding="utf-8").splitlines()[0] == "id,text"

    # Validation errors
    with pytest.raises(UsageError):
        transform.sample_dataset_file(src, tmp_path / "bad.csv")
    with pytest.raises(UsageError):
        transform.sample_dataset_file(src, tmp_path / "bad.csv", n=0)
    with pytest.raises(UsageError):
        transform.sample_dataset_file(src, tmp_path / "bad.csv", ratio=1.5)
