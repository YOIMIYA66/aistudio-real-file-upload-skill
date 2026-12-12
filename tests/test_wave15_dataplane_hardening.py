"""Wave 15 tests: data-plane hardening across security.py, sanitizer.py, and transform.py."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from aistudio_dataset_guard import sanitizer, security, transform
from aistudio_dataset_guard.exceptions import UsageError


def test_security_redacts_full_pem_block_and_detects_google_slack_jwt_keys(
    tmp_path: Path,
) -> None:
    pem_secret = (
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "MIIEowIBAAKCAQEA7VJTUt9Us8cKjMzEfYyjiWA4R4/M2bS1GB4t7\n"
        "SUPER_SECRET_PRIVATE_KEY_BODY_LINE_2\n"
        "-----END RSA PRIVATE KEY-----\n"
    )
    google_key = "AIza" + "A" * 35
    slack_key = "xoxb-1234567890-abcdef123456"
    jwt_tok = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    anthropic_key = "sk-ant-" + "Z" * 24

    target = tmp_path / "leaks.txt"
    target.write_text(
        f"{pem_secret}google={google_key}\nslack={slack_key}\njwt={jwt_tok}\nanth={anthropic_key}\n",
        encoding="utf-8",
    )

    res = security.scan_dataset_files([(target, "leaks.txt")], redact=True, apply=True)
    assert res["countsByRule"]["secret_private_key"] == 1
    assert res["countsByRule"]["secret_google_api_key"] == 1
    assert res["countsByRule"]["secret_slack_token"] == 1
    assert res["countsByRule"]["secret_jwt_token"] == 1
    assert res["countsByRule"]["secret_openai_or_api_key"] == 1

    redacted = target.read_text(encoding="utf-8")
    assert "SUPER_SECRET_PRIVATE_KEY_BODY_LINE_2" not in redacted
    assert "MIIEowIBAAKCAQEA7VJTUt9Us8cKjMzEfYyjiWA4R4" not in redacted
    assert "[REDACTED_PRIVATE_KEY]" in redacted
    assert "[REDACTED_GOOGLE_KEY]" in redacted
    assert "[REDACTED_SLACK_TOKEN]" in redacted
    assert "[REDACTED_JWT]" in redacted
    assert "[REDACTED_API_KEY]" in redacted
    assert not list(tmp_path.glob("*.tmp"))


def test_filter_jsonl_in_place_is_atomic_and_preserves_original_on_error(
    tmp_path: Path,
) -> None:
    corpus = tmp_path / "train.jsonl"
    corpus.write_text(
        '{"text": "hello world dataset"}\n'
        '{"text": "hi"}\n'
        '{"text": "hello world dataset!"}\n',
        encoding="utf-8",
    )

    # In-place filter (input == output) MUST NOT truncate before reading
    res = transform.filter_jsonl_file(
        corpus,
        corpus,
        min_chars=5,
        dedupe_normalized=True,
        force=True,
    )
    assert res["total"] == 3
    assert res["kept"] == 1
    assert res["droppedLength"] == 1
    assert res["droppedDuplicate"] == 1
    assert corpus.read_text(encoding="utf-8").strip() == '{"text": "hello world dataset"}'
    assert not list(tmp_path.glob("*.tmp"))

    # Failed in-place filter (drop_invalid=False) MUST leave original file untouched
    bad_corpus = tmp_path / "bad.jsonl"
    original_content = '{"text": "ok"}\nnot-json\n'
    bad_corpus.write_text(original_content, encoding="utf-8")
    with pytest.raises(UsageError, match="Invalid JSONL line 2"):
        transform.filter_jsonl_file(bad_corpus, bad_corpus, drop_invalid=False, force=True)
    assert bad_corpus.read_text(encoding="utf-8") == original_content
    assert not list(tmp_path.glob("*.tmp"))


def test_convert_rejects_invalid_utf8_and_sanitizer_rejects_symlinks_and_bad_prefix(
    tmp_path: Path,
) -> None:
    bad_bin = tmp_path / "bad.jsonl"
    bad_bin.write_bytes(b"\xff\xfe\x00\x80invalid-utf8")
    with pytest.raises(UsageError, match="not valid UTF-8"):
        transform.convert_dataset_file(bad_bin, tmp_path / "out.csv", target_format="csv")

    good = tmp_path / "good.jsonl"
    good.write_bytes(b"\xef\xbb\xbf{\"a\": 1}\r\n")
    with pytest.raises(UsageError, match="Invalid shard prefix"):
        sanitizer.split_dataset_file(good, prefix="..", dry_run=True)

    link_file = tmp_path / "link.jsonl"
    try:
        os.symlink(good, link_file)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable on this platform")

    with pytest.raises(UsageError, match="symbolic link"):
        sanitizer.fix_dataset_files([(link_file, "link.jsonl")], apply=True)
    with pytest.raises(UsageError, match="symbolic link"):
        transform.convert_dataset_file(good, link_file, target_format="jsonl", force=True)
