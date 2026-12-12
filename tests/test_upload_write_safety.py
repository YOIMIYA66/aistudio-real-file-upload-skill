from __future__ import annotations

import base64
import io
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

if "requests" not in sys.modules:
    sys.modules["requests"] = types.SimpleNamespace()

from aistudio_dataset_guard import (
    cli,
    client,
    lfs,
    snapshot,
    verifier,
)
from aistudio_dataset_guard import config as guard_config
from aistudio_dataset_guard.exceptions import GuardError


class UploadWriteSafetyTests(unittest.TestCase):
    repo_id = "Owner/repo"

    @staticmethod
    def gitattributes_info(sha: str = "attrs-sha", text: str | None = None) -> dict[str, object]:
        if text is None:
            text = "*.jsonl filter=lfs diff=lfs merge=lfs -text\n*.bin binary\n"
        return {
            "sha": sha,
            "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
        }

    def preview_lfs_manifest(
        self,
        manifest_path: Path,
        *,
        info: dict[str, object] | None = None,
        extensions: set[str] | None = None,
    ) -> tuple[str, str]:
        with (
            patch.object(client, "get_contents", return_value=info or self.gitattributes_info()),
            patch.object(client, "request_json") as request_json,
            redirect_stdout(io.StringIO()) as output,
            redirect_stderr(io.StringIO()),
        ):
            with self.assertRaises(GuardError):
                lfs.remove_lfs_rules(
                    self.repo_id,
                    "token",
                    extensions or {".jsonl"},
                    manifest_path=manifest_path,
                )
        request_json.assert_not_called()
        manifest_digest = next(
            line.split("\t", 1)[1]
            for line in output.getvalue().splitlines()
            if line.startswith("LFS_RULE_MANIFEST_SHA256\t")
        )
        return output.getvalue(), manifest_digest

    def test_existing_target_is_blocked_by_default_before_any_write(self) -> None:
        files = [(Path("train.jsonl"), "train.jsonl")]
        with (
            patch.object(client, "get_contents", return_value={"sha": "remote-sha"}),
            patch.object(client, "request_json") as request_json,
            redirect_stderr(io.StringIO()),
        ):
            with self.assertRaises(GuardError):
                verifier.preflight_upload_targets(
                    self.repo_id,
                    "token",
                    files,
                    overwrite_existing=False,
                )
        request_json.assert_not_called()

    def test_expected_remote_sha_rejects_a_changed_target(self) -> None:
        files = [(Path("train.jsonl"), "train.jsonl")]
        with (
            patch.object(client, "get_contents", return_value={"sha": "replacement-sha"}),
            redirect_stderr(io.StringIO()),
        ):
            with self.assertRaises(GuardError):
                verifier.preflight_upload_targets(
                    self.repo_id,
                    "token",
                    files,
                    overwrite_existing=True,
                    expected_remote_sha="approved-sha",
                )

    def test_explicit_overwrite_is_bound_to_preflight_sha(self) -> None:
        files = [(Path("train.jsonl"), "train.jsonl")]
        with (
            patch.object(client, "get_contents", return_value={"sha": "approved-sha"}),
            redirect_stdout(io.StringIO()) as output,
        ):
            authorized = verifier.preflight_upload_targets(
                self.repo_id,
                "token",
                files,
                overwrite_existing=True,
                expected_remote_sha="approved-sha",
            )
        self.assertEqual({"train.jsonl": "approved-sha"}, authorized)
        self.assertIn("OVERWRITE_TARGET\ttrain.jsonl\tsha=approved-sha", output.getvalue())

        with patch.object(client, "request_json") as request_json:
            client.write_file(
                self.repo_id,
                "train.jsonl",
                b"{}\n",
                "token",
                "upload real file train.jsonl",
                authorized_remote_sha=authorized["train.jsonl"],
            )
        request_json.assert_called_once()
        method, url, token = request_json.call_args.args
        self.assertEqual("PUT", method)
        self.assertEqual(client.api_url(self.repo_id, "train.jsonl"), url)
        self.assertEqual("token", token)
        self.assertEqual("approved-sha", request_json.call_args.kwargs["json"]["sha"])

    def test_default_lfs_scope_is_derived_only_from_uploaded_extensions(self) -> None:
        files = [
            (Path("train.jsonl"), "data/train.jsonl"),
            (Path("README.md"), "README.md"),
        ]
        self.assertEqual({".jsonl"}, snapshot.upload_extensions(files, None))
        self.assertEqual(
            {".json", ".csv"},
            snapshot.upload_extensions(files, ".json,.csv"),
        )

    def test_configuration_targets_cannot_use_ordinary_overwrite_authority(self) -> None:
        for repo_path in (".gitattributes", "nested/.gitattributes"):
            for overwrite in (False, True):
                with (
                    self.subTest(path=repo_path, overwrite=overwrite),
                    patch.object(client, "get_contents") as get_contents,
                    patch.object(client, "request_json") as request_json,
                    redirect_stderr(io.StringIO()) as errors,
                ):
                    with self.assertRaises(GuardError):
                        verifier.preflight_upload_targets(
                            self.repo_id,
                            "token",
                            [(Path("local.txt"), repo_path)],
                            overwrite_existing=overwrite,
                        )
                self.assertIn("not an ordinary upload target", errors.getvalue())
                get_contents.assert_not_called()
                request_json.assert_not_called()

    def test_directory_upload_rejects_configuration_before_any_write(self) -> None:
        for repo_path in (".gitattributes", "nested/.gitattributes"):
            with self.subTest(path=repo_path), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                (root / "train.jsonl").write_text("{}\n", encoding="utf-8")
                config = root / repo_path
                config.parent.mkdir(parents=True, exist_ok=True)
                config.write_text("*.jsonl text\n", encoding="utf-8")
                with (
                    patch.object(
                        sys,
                        "argv",
                        [
                            "upload_real_files.py",
                            "--repo-id",
                            self.repo_id,
                            "--local-dir",
                            str(root),
                        ],
                    ),
                    patch.object(guard_config, "token_from_env", return_value="token"),
                    patch.object(client, "get_contents", return_value=None),
                    patch.object(client, "request_json") as request_json,
                    redirect_stderr(io.StringIO()) as errors,
                ):
                    with self.assertRaises(SystemExit):
                        cli.main()
                self.assertIn("not an ordinary upload target", errors.getvalue())
                request_json.assert_not_called()

    def test_lfs_rule_change_is_preview_only_without_explicit_config_authorization(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path = Path(temp_dir) / "lfs-change.json"
            output, manifest_digest = self.preview_lfs_manifest(manifest_path)
            self.assertTrue(manifest_path.is_file())
        self.assertIn("GITATTRIBUTES_CHANGE\t.gitattributes\tsha=attrs-sha", output)
        self.assertIn("REMOVE_LFS_RULE\t*.jsonl filter=lfs", output)
        self.assertIn(f"LFS_RULE_MANIFEST_SHA256\t{manifest_digest}", output)

    def test_lfs_rule_change_is_bound_to_approved_manifest_and_gitattributes_sha(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path = Path(temp_dir) / "lfs-change.json"
            _output, manifest_digest = self.preview_lfs_manifest(
                manifest_path,
                info=self.gitattributes_info("approved-sha"),
            )
            with (
                patch.object(
                    client, "get_contents", return_value=self.gitattributes_info("new-sha")
                ),
                patch.object(client, "request_json") as request_json,
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                with self.assertRaises(GuardError):
                    lfs.remove_lfs_rules(
                        self.repo_id,
                        "token",
                        {".jsonl"},
                        manifest_path=manifest_path,
                        manifest_sha256=manifest_digest,
                        confirm=True,
                        expected_gitattributes_sha="approved-sha",
                    )
            request_json.assert_not_called()

            with (
                patch.object(
                    client, "get_contents", return_value=self.gitattributes_info("approved-sha")
                ),
                patch.object(client, "request_json") as request_json,
                redirect_stdout(io.StringIO()),
            ):
                removed = lfs.remove_lfs_rules(
                    self.repo_id,
                    "token",
                    {".jsonl"},
                    manifest_path=manifest_path,
                    manifest_sha256=manifest_digest,
                    confirm=True,
                    expected_gitattributes_sha="approved-sha",
                )
        self.assertEqual(["*.jsonl filter=lfs diff=lfs merge=lfs -text"], removed)
        request_json.assert_called_once()
        self.assertEqual("PUT", request_json.call_args.args[0])
        self.assertEqual("approved-sha", request_json.call_args.kwargs["json"]["sha"])

    def test_lfs_confirmation_rejects_a_broader_rule_selection_at_the_same_remote_sha(self) -> None:
        text = (
            "*.jsonl filter=lfs diff=lfs merge=lfs -text\n"
            "*.csv filter=lfs diff=lfs merge=lfs -text\n"
            "*.bin binary\n"
        )
        info = self.gitattributes_info("approved-sha", text)
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path = Path(temp_dir) / "lfs-change.json"
            _output, manifest_digest = self.preview_lfs_manifest(
                manifest_path,
                info=info,
                extensions={".jsonl"},
            )
            with (
                patch.object(client, "get_contents", return_value=info),
                patch.object(client, "request_json") as request_json,
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                with self.assertRaises(GuardError):
                    lfs.remove_lfs_rules(
                        self.repo_id,
                        "token",
                        {".jsonl", ".csv"},
                        manifest_path=manifest_path,
                        manifest_sha256=manifest_digest,
                        confirm=True,
                        expected_gitattributes_sha="approved-sha",
                    )
        request_json.assert_not_called()

    def test_lfs_manifest_preserves_and_accepts_exact_duplicate_rules(self) -> None:
        rule = "*.jsonl filter=lfs diff=lfs merge=lfs -text"
        info = self.gitattributes_info(text=f"{rule}\n{rule}\n*.bin binary\n")
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path = Path(temp_dir) / "lfs-change.json"
            _output, digest = self.preview_lfs_manifest(manifest_path, info=info)
            with (
                patch.object(client, "get_contents", return_value=info),
                patch.object(client, "request_json") as request_json,
                redirect_stdout(io.StringIO()),
            ):
                removed = lfs.remove_lfs_rules(
                    self.repo_id,
                    "token",
                    {".jsonl"},
                    manifest_path=manifest_path,
                    manifest_sha256=digest,
                    confirm=True,
                    expected_gitattributes_sha="attrs-sha",
                )
        self.assertEqual([rule, rule], removed)
        request_json.assert_called_once()
        self.assertEqual(
            b"*.bin binary\n",
            base64.b64decode(request_json.call_args.kwargs["json"]["content"]),
        )

    def test_main_lfs_dry_run_validates_approval_without_config_or_upload_writes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            local_file = root / "train.jsonl"
            local_file.write_text("{}\n", encoding="utf-8")
            manifest_path = root / "lfs-change.json"
            _output, digest = self.preview_lfs_manifest(manifest_path)
            original_manifest = manifest_path.read_bytes()
            argv = [
                "upload_real_files.py",
                "--repo-id",
                self.repo_id,
                "--local-file",
                str(local_file),
                "--path-in-repo",
                "train.jsonl",
                "--remove-lfs-rules",
                "--confirm-lfs-rule-change",
                "--expected-gitattributes-sha",
                "attrs-sha",
                "--lfs-rule-manifest",
                str(manifest_path),
                "--lfs-rule-manifest-sha256",
                digest,
                "--dry-run",
                "--verify",
            ]
            for remote_sha in ("attrs-sha", "changed-sha"):
                with (
                    self.subTest(remote_sha=remote_sha),
                    patch.object(sys, "argv", argv),
                    patch.object(guard_config, "token_from_env", return_value="token"),
                    patch.object(
                        client,
                        "get_contents",
                        side_effect=[None, self.gitattributes_info(remote_sha)],
                    ),
                    patch.object(client, "request_json") as request_json,
                    patch.object(verifier, "verify_file") as verify_file,
                    redirect_stdout(io.StringIO()) as output,
                    redirect_stderr(io.StringIO()),
                ):
                    if remote_sha == "attrs-sha":
                        cli.main()
                        self.assertIn("WOULD_REMOVE_LFS_RULE\t", output.getvalue())
                        self.assertIn("WOULD_UPLOAD\ttrain.jsonl", output.getvalue())
                        self.assertFalse(
                            any(
                                line.startswith("REMOVED_LFS_RULE\t")
                                for line in output.getvalue().splitlines()
                            )
                        )
                    else:
                        with self.assertRaises(SystemExit):
                            cli.main()
                request_json.assert_not_called()
                verify_file.assert_not_called()
                self.assertEqual(original_manifest, manifest_path.read_bytes())

    def test_main_dry_run_does_not_create_or_overwrite_upload_targets(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            local_file = Path(temp_dir) / "train.jsonl"
            local_file.write_text("{}\n", encoding="utf-8")
            for existing in (False, True):
                argv = [
                    "upload_real_files.py",
                    "--repo-id",
                    self.repo_id,
                    "--local-file",
                    str(local_file),
                    "--path-in-repo",
                    "train.jsonl",
                    "--dry-run",
                ]
                if existing:
                    argv += ["--overwrite-existing", "--expected-remote-sha", "remote-sha"]
                with (
                    self.subTest(existing=existing),
                    patch.object(sys, "argv", argv),
                    patch.object(guard_config, "token_from_env", return_value="token"),
                    patch.object(
                        client,
                        "get_contents",
                        return_value={"sha": "remote-sha"} if existing else None,
                    ),
                    patch.object(client, "request_json") as request_json,
                    redirect_stdout(io.StringIO()) as output,
                ):
                    cli.main()
                self.assertIn("WOULD_UPLOAD\ttrain.jsonl", output.getvalue())
                request_json.assert_not_called()

    def test_lfs_confirmation_rejects_a_manifest_changed_after_approval_before_remote_read(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path = Path(temp_dir) / "lfs-change.json"
            _output, manifest_digest = self.preview_lfs_manifest(manifest_path)
            manifest_path.write_text(
                manifest_path.read_text(encoding="utf-8").replace(".jsonl", ".csv"),
                encoding="utf-8",
            )
            with (
                patch.object(client, "get_contents") as get_contents,
                patch.object(client, "request_json") as request_json,
                redirect_stderr(io.StringIO()),
            ):
                with self.assertRaises(GuardError):
                    lfs.remove_lfs_rules(
                        self.repo_id,
                        "token",
                        {".jsonl"},
                        manifest_path=manifest_path,
                        manifest_sha256=manifest_digest,
                        confirm=True,
                        expected_gitattributes_sha="attrs-sha",
                    )
        get_contents.assert_not_called()
        request_json.assert_not_called()

    def test_main_preflights_all_targets_before_lfs_or_file_writes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            local_file = Path(temp_dir) / "train.jsonl"
            local_file.write_text("{}\n", encoding="utf-8")
            with (
                patch.object(
                    sys,
                    "argv",
                    [
                        "upload_real_files.py",
                        "--repo-id",
                        self.repo_id,
                        "--local-file",
                        str(local_file),
                        "--path-in-repo",
                        "train.jsonl",
                        "--remove-lfs-rules",
                        "--lfs-rule-manifest",
                        str(Path(temp_dir) / "lfs-change.json"),
                    ],
                ),
                patch.object(guard_config, "token_from_env", return_value="token"),
                patch.object(client, "get_contents", return_value={"sha": "existing-sha"}),
                patch.object(lfs, "remove_lfs_rules") as remove_lfs_rules,
                patch.object(client, "write_file") as write_file,
                redirect_stderr(io.StringIO()),
            ):
                with self.assertRaises(SystemExit):
                    cli.main()
            remove_lfs_rules.assert_not_called()
            write_file.assert_not_called()

    def test_main_does_not_upload_when_lfs_config_change_awaits_authorization(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            local_file = Path(temp_dir) / "train.jsonl"
            local_file.write_text("{}\n", encoding="utf-8")
            with (
                patch.object(
                    sys,
                    "argv",
                    [
                        "upload_real_files.py",
                        "--repo-id",
                        self.repo_id,
                        "--local-file",
                        str(local_file),
                        "--path-in-repo",
                        "train.jsonl",
                        "--remove-lfs-rules",
                        "--lfs-rule-manifest",
                        str(Path(temp_dir) / "lfs-change.json"),
                    ],
                ),
                patch.object(guard_config, "token_from_env", return_value="token"),
                patch.object(client, "get_contents", side_effect=[None, self.gitattributes_info()]),
                patch.object(client, "request_json") as request_json,
                patch.object(client, "write_file") as write_file,
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                with self.assertRaises(SystemExit):
                    cli.main()
            request_json.assert_not_called()
            write_file.assert_not_called()


if __name__ == "__main__":
    unittest.main()
