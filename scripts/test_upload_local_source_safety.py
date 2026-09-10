from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch


if "requests" not in sys.modules:
    sys.modules["requests"] = types.SimpleNamespace()

MODULE_PATH = Path(__file__).with_name("upload_real_files.py")
SPEC = importlib.util.spec_from_file_location("upload_real_files_local_source_safety", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Unable to load {MODULE_PATH}")
UPLOAD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(UPLOAD)


class UploadLocalSourceSafetyTests(unittest.TestCase):
    repo_id = "Owner/repo"

    @staticmethod
    def info_for_bytes(data: bytes, sha: str = "attrs-sha") -> dict[str, object]:
        return {"sha": sha, "content": base64.b64encode(data).decode("ascii")}

    def test_real_symlink_file_is_rejected_before_token_or_remote_access(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            outside = root / "outside.jsonl"
            outside.write_text("secret\n", encoding="utf-8")
            link = root / "link.jsonl"
            try:
                os.symlink(outside, link)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"symlink creation is unavailable on this runner: {exc}")

            with (
                patch.object(sys, "argv", [
                    "upload_real_files.py", "--repo-id", self.repo_id,
                    "--local-file", str(link), "--path-in-repo", "train.jsonl",
                ]),
                patch.object(UPLOAD, "token_from_env") as token_from_env,
                patch.object(UPLOAD, "get_contents") as get_contents,
                patch.object(UPLOAD, "request_json") as request_json,
                redirect_stderr(io.StringIO()) as errors,
            ):
                with self.assertRaises(SystemExit):
                    UPLOAD.main()
            self.assertIn("symbolic link", errors.getvalue())
            token_from_env.assert_not_called()
            get_contents.assert_not_called()
            request_json.assert_not_called()

    def test_directory_reparse_like_entry_is_rejected_before_token(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            safe = root / "train.jsonl"
            unsafe = root / "linked.jsonl"
            safe.write_text("{}\n", encoding="utf-8")
            unsafe.write_text("outside-like\n", encoding="utf-8")
            real_link_test = UPLOAD._is_link_or_reparse

            def fake_link_test(path: Path) -> bool:
                if Path(path).name == "linked.jsonl":
                    return True
                return real_link_test(Path(path))

            with (
                patch.object(sys, "argv", [
                    "upload_real_files.py", "--repo-id", self.repo_id,
                    "--local-dir", str(root),
                ]),
                patch.object(UPLOAD, "_is_link_or_reparse", side_effect=fake_link_test),
                patch.object(UPLOAD, "token_from_env") as token_from_env,
                patch.object(UPLOAD, "get_contents") as get_contents,
                patch.object(UPLOAD, "request_json") as request_json,
                redirect_stderr(io.StringIO()) as errors,
            ):
                with self.assertRaises(SystemExit):
                    UPLOAD.main()
            self.assertIn("reparse point", errors.getvalue())
            token_from_env.assert_not_called()
            get_contents.assert_not_called()
            request_json.assert_not_called()

    def test_lfs_rewrite_preserves_bom_crlf_and_trailing_blank_lines(self) -> None:
        rule = b"*.jsonl filter=lfs diff=lfs merge=lfs -text\r\n"
        original = UPLOAD.UTF8_BOM + rule + b"*.bin binary\r\n\r\n"
        info = self.info_for_bytes(original)
        expected = UPLOAD.UTF8_BOM + b"*.bin binary\r\n\r\n"

        with tempfile.TemporaryDirectory() as temp_dir:
            manifest = Path(temp_dir) / "lfs.json"
            with (
                patch.object(UPLOAD, "get_contents", return_value=info),
                patch.object(UPLOAD, "request_json") as request_json,
                redirect_stdout(io.StringIO()) as preview,
                redirect_stderr(io.StringIO()),
            ):
                with self.assertRaises(SystemExit):
                    UPLOAD.remove_lfs_rules(
                        self.repo_id, "token", {".jsonl"}, manifest_path=manifest
                    )
            request_json.assert_not_called()
            digest = next(
                line.split("\t", 1)[1]
                for line in preview.getvalue().splitlines()
                if line.startswith("LFS_RULE_MANIFEST_SHA256\t")
            )
            payload = __import__("json").loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(hashlib.sha256(expected).hexdigest(), payload["replacementContentSha256"])

            with (
                patch.object(UPLOAD, "get_contents", return_value=info),
                patch.object(UPLOAD, "request_json") as request_json,
                redirect_stdout(io.StringIO()),
            ):
                removed = UPLOAD.remove_lfs_rules(
                    self.repo_id,
                    "token",
                    {".jsonl"},
                    manifest_path=manifest,
                    manifest_sha256=digest,
                    confirm=True,
                    expected_gitattributes_sha="attrs-sha",
                )
            self.assertEqual(["*.jsonl filter=lfs diff=lfs merge=lfs -text"], removed)
            request_json.assert_called_once()
            written = base64.b64decode(request_json.call_args.kwargs["json"]["content"])
            self.assertEqual(expected, written)

    def test_invalid_utf8_gitattributes_fails_closed_without_write(self) -> None:
        info = self.info_for_bytes(b"*.jsonl filter=lfs \xff\n")
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest = Path(temp_dir) / "lfs.json"
            with (
                patch.object(UPLOAD, "get_contents", return_value=info),
                patch.object(UPLOAD, "request_json") as request_json,
                redirect_stderr(io.StringIO()) as errors,
            ):
                with self.assertRaises(SystemExit):
                    UPLOAD.remove_lfs_rules(
                        self.repo_id, "token", {".jsonl"}, manifest_path=manifest
                    )
            self.assertIn("not valid UTF-8", errors.getvalue())
            request_json.assert_not_called()
            self.assertFalse(manifest.exists())


if __name__ == "__main__":
    unittest.main()
