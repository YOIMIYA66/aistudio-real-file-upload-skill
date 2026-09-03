from __future__ import annotations

import importlib.util
import io
import sys
import types
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch


if "requests" not in sys.modules:
    sys.modules["requests"] = types.SimpleNamespace()

MODULE_PATH = Path(__file__).with_name("upload_real_files.py")
SPEC = importlib.util.spec_from_file_location("upload_real_files_path_safety", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Unable to load {MODULE_PATH}")
UPLOAD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(UPLOAD)


class UploadPathSafetyTests(unittest.TestCase):
    def assert_rejected(self, callback) -> None:
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                callback()

    def test_repo_id_is_exactly_owner_and_repository(self) -> None:
        self.assertEqual("Owner/repo", UPLOAD.normalize_repo_id(" Owner/repo "))
        for value in (
            "Owner/repo/extra",
            "Owner\\repo",
            "../repo",
            "Owner/..",
            "/Owner/repo",
            "Owner/repo\nOther/repo",
        ):
            with self.subTest(value=value):
                self.assert_rejected(lambda value=value: UPLOAD.normalize_repo_id(value))

    def test_normal_repo_file_paths_reject_traversal_absolute_and_directory_like_forms(self) -> None:
        self.assertEqual("data/train.jsonl", UPLOAD.normalize_repo_path(r"data\train.jsonl"))
        for value in (
            "../Other/repo/file.jsonl",
            "data/../file.jsonl",
            "data//file.jsonl",
            "/data/file.jsonl",
            r"\data\file.jsonl",
            r"C:\data\file.jsonl",
            "data/./file.jsonl",
            "data/file.jsonl\x00secret",
            "data/",
            "data\\",
        ):
            with self.subTest(value=value):
                self.assert_rejected(lambda value=value: UPLOAD.normalize_repo_path(value))

    def test_prefix_paths_may_use_a_trailing_separator_without_becoming_file_paths(self) -> None:
        self.assertEqual("data", UPLOAD.normalize_repo_prefix("data/"))
        self.assertEqual("data", UPLOAD.normalize_repo_prefix("data\\"))
        self.assertEqual("nested/data", UPLOAD.normalize_repo_prefix(r"nested\data/"))

    def test_exact_backslash_paths_preserve_identity_and_reject_unsafe_forms(self) -> None:
        exact = r"nested\train.jsonl"
        self.assertEqual(exact, UPLOAD.validate_exact_repo_path(exact))
        self.assertTrue(UPLOAD.exact_api_url("Owner/repo", exact).endswith("nested%5Ctrain.jsonl"))
        for value in (
            r"..\victim.jsonl",
            r"nested\..\victim.jsonl",
            r"C:\victim.jsonl",
            r"\\server\share",
            "nested/",
            "nested\\",
        ):
            with self.subTest(value=value):
                self.assert_rejected(lambda value=value: UPLOAD.validate_exact_repo_path(value))

    def test_unsafe_path_is_rejected_before_token_access_or_remote_request(self) -> None:
        with (
            patch.object(
                sys,
                "argv",
                [
                    "upload_real_files.py",
                    "--repo-id",
                    "Owner/repo",
                    "--local-file",
                    __file__,
                    "--path-in-repo",
                    "../../Other/repo/train.jsonl",
                ],
            ),
            patch.object(UPLOAD, "token_from_env") as token_from_env,
            patch.object(UPLOAD, "get_contents") as get_contents,
            redirect_stderr(io.StringIO()),
        ):
            with self.assertRaises(SystemExit):
                UPLOAD.main()
        token_from_env.assert_not_called()
        get_contents.assert_not_called()

    def test_directory_like_upload_target_is_rejected_before_token_access(self) -> None:
        with (
            patch.object(
                sys,
                "argv",
                [
                    "upload_real_files.py",
                    "--repo-id",
                    "Owner/repo",
                    "--local-file",
                    __file__,
                    "--path-in-repo",
                    "data/",
                ],
            ),
            patch.object(UPLOAD, "token_from_env") as token_from_env,
            redirect_stderr(io.StringIO()),
        ):
            with self.assertRaises(SystemExit):
                UPLOAD.main()
        token_from_env.assert_not_called()


if __name__ == "__main__":
    unittest.main()
