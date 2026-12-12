from __future__ import annotations

import hashlib
import io
import json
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
    cleanup,
    cli,
    client,
    snapshot,
)
from aistudio_dataset_guard import config as guard_config
from aistudio_dataset_guard import manifest as guard_manifest
from aistudio_dataset_guard.exceptions import GuardError


class UploadSafetyTests(unittest.TestCase):
    repo_id = "Owner/repo"
    exact_path = r"nested\train.jsonl"
    remote_sha = "remote-sha"

    def write_manifest(self, directory: str, *, sha: str | None = None) -> tuple[Path, str]:
        manifest_path = Path(directory) / "backslash-cleanup.json"
        return guard_manifest.write_backslash_manifest(
            manifest_path,
            self.repo_id,
            [{"path": self.exact_path, "sha": sha or self.remote_sha}],
        )

    def write_prefix_manifest(
        self,
        directory: str,
        *,
        entries: list[dict[str, str]] | None = None,
    ) -> tuple[Path, str]:
        manifest_path = Path(directory) / "prefix-cleanup.json"
        return guard_manifest.write_prefix_manifest(
            manifest_path,
            self.repo_id,
            "data/",
            entries or [{"path": "data/train.jsonl", "sha": "prefix-sha"}],
        )

    def test_exact_url_preserves_literal_backslash(self) -> None:
        exact = client.exact_api_url(self.repo_id, self.exact_path)
        normalized = client.api_url(self.repo_id, self.exact_path)
        self.assertTrue(exact.endswith("nested%5Ctrain.jsonl"))
        self.assertTrue(normalized.endswith("nested/train.jsonl"))

    def test_preview_writes_repo_path_and_sha_manifest_without_deleting(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            local_file = root / "nested" / "train.jsonl"
            local_file.parent.mkdir()
            local_file.write_text("{}\n", encoding="utf-8")
            manifest_path = root / "cleanup.json"
            with (
                patch.object(cleanup.os.path, "relpath", return_value=self.exact_path),
                patch.object(client, "get_exact_contents", return_value={"sha": self.remote_sha}),
                patch.object(client, "request_json") as request_json,
                redirect_stdout(io.StringIO()) as output,
            ):
                cleanup.preview_backslash_paths(
                    self.repo_id,
                    "token",
                    root,
                    [(local_file, "nested/train.jsonl")],
                    manifest_path,
                )

            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest_digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
            self.assertEqual(guard_manifest.BACKSLASH_MANIFEST_SCHEMA, payload["schemaVersion"])
            self.assertEqual(self.repo_id, payload["repoId"])
            self.assertEqual(
                [{"path": self.exact_path, "sha": self.remote_sha}],
                payload["entries"],
            )
            self.assertIn("PREVIEW", output.getvalue())
            self.assertIn(f"MANIFEST_SHA256\t{manifest_digest}", output.getvalue())
            request_json.assert_not_called()

    def test_preview_refuses_to_overwrite_an_existing_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path, _digest = self.write_manifest(temp_dir)
            original = manifest_path.read_bytes()
            with redirect_stderr(io.StringIO()):
                with self.assertRaises(GuardError):
                    guard_manifest.write_backslash_manifest(
                        manifest_path,
                        self.repo_id,
                        [{"path": r"other\file.jsonl", "sha": "other-sha"}],
                    )
            self.assertEqual(original, manifest_path.read_bytes())

    def test_confirmation_deletes_only_manifest_path_at_manifest_sha(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path, manifest_digest = self.write_manifest(temp_dir)
            with (
                patch.object(
                    client, "get_exact_contents", return_value={"sha": self.remote_sha}
                ) as get_exact,
                patch.object(client, "request_json") as request_json,
                patch.object(cleanup, "discover_backslash_paths") as discover,
                redirect_stdout(io.StringIO()) as output,
            ):
                cleanup.confirm_backslash_manifest(
                    self.repo_id,
                    "token",
                    manifest_path,
                    manifest_digest,
                    dry_run=False,
                )

            get_exact.assert_called_once_with(self.repo_id, self.exact_path, "token")
            discover.assert_not_called()
            request_json.assert_called_once_with(
                "DELETE",
                client.exact_api_url(self.repo_id, self.exact_path),
                "token",
                json={
                    "branch": "master",
                    "message": f"remove mistaken backslash path {self.exact_path}",
                    "sha": self.remote_sha,
                },
            )
            self.assertIn("DELETED_BACKSLASH_PATH", output.getvalue())

    def test_confirmation_rejects_sha_change_before_any_delete(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path, manifest_digest = self.write_manifest(temp_dir)
            with (
                patch.object(client, "get_exact_contents", return_value={"sha": "replacement-sha"}),
                patch.object(client, "request_json") as request_json,
                redirect_stderr(io.StringIO()),
            ):
                with self.assertRaises(GuardError):
                    cleanup.confirm_backslash_manifest(
                        self.repo_id,
                        "token",
                        manifest_path,
                        manifest_digest,
                        dry_run=False,
                    )
            request_json.assert_not_called()

    def test_confirmation_rejects_repository_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path, manifest_digest = self.write_manifest(temp_dir)
            with redirect_stderr(io.StringIO()):
                with self.assertRaises(GuardError):
                    guard_manifest.load_backslash_manifest(
                        manifest_path, "Other/repo", manifest_digest
                    )

    def test_confirmation_rejects_unapproved_manifest_digest_before_remote_reads(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path, _manifest_digest = self.write_manifest(temp_dir)
            with (
                patch.object(client, "get_exact_contents") as get_exact,
                patch.object(client, "request_json") as request_json,
                redirect_stderr(io.StringIO()),
            ):
                with self.assertRaises(GuardError):
                    cleanup.confirm_backslash_manifest(
                        self.repo_id,
                        "token",
                        manifest_path,
                        "0" * 64,
                        dry_run=False,
                    )
            get_exact.assert_not_called()
            request_json.assert_not_called()

    def test_dry_run_validates_manifest_without_deleting(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path, manifest_digest = self.write_manifest(temp_dir)
            with (
                patch.object(client, "get_exact_contents", return_value={"sha": self.remote_sha}),
                patch.object(client, "request_json") as request_json,
                redirect_stdout(io.StringIO()) as output,
            ):
                cleanup.confirm_backslash_manifest(
                    self.repo_id,
                    "token",
                    manifest_path,
                    manifest_digest,
                    dry_run=True,
                )
            self.assertIn("DRY_RUN", output.getvalue())
            request_json.assert_not_called()

    def test_confirmation_can_resume_after_a_partial_delete_failure(self) -> None:
        entries = [
            {"path": r"one\file.jsonl", "sha": "sha-one"},
            {"path": r"two\file.jsonl", "sha": "sha-two"},
            {"path": r"three\file.jsonl", "sha": "sha-three"},
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path, manifest_digest = guard_manifest.write_backslash_manifest(
                Path(temp_dir) / "retry.json",
                self.repo_id,
                entries,
            )

            with (
                patch.object(
                    client,
                    "get_exact_contents",
                    side_effect=[{"sha": entry["sha"]} for entry in entries],
                ),
                patch.object(
                    client,
                    "request_json",
                    side_effect=[{}, RuntimeError("temporary network failure")],
                ) as first_requests,
                redirect_stdout(io.StringIO()),
            ):
                with self.assertRaisesRegex(RuntimeError, "temporary network failure"):
                    cleanup.confirm_backslash_manifest(
                        self.repo_id,
                        "token",
                        manifest_path,
                        manifest_digest,
                        dry_run=False,
                    )
            self.assertEqual(2, first_requests.call_count)

            with (
                patch.object(
                    client,
                    "get_exact_contents",
                    side_effect=[None, {"sha": "sha-two"}, {"sha": "sha-three"}],
                ),
                patch.object(client, "request_json") as retry_requests,
                redirect_stdout(io.StringIO()) as retry_output,
            ):
                cleanup.confirm_backslash_manifest(
                    self.repo_id,
                    "token",
                    manifest_path,
                    manifest_digest,
                    dry_run=False,
                )

            self.assertIn("ALREADY_DELETED\t" + r"one\file.jsonl", retry_output.getvalue())
            self.assertEqual(2, retry_requests.call_count)
            retried_urls = [call.args[1] for call in retry_requests.call_args_list]
            self.assertEqual(
                [
                    client.exact_api_url(self.repo_id, r"two\file.jsonl"),
                    client.exact_api_url(self.repo_id, r"three\file.jsonl"),
                ],
                retried_urls,
            )

    def test_preview_mode_does_not_upload(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            local_file = Path(temp_dir) / "train.jsonl"
            manifest_path = Path(temp_dir) / "cleanup.json"
            local_file.write_text("{}\n", encoding="utf-8")
            with (
                patch.object(
                    sys,
                    "argv",
                    [
                        "upload_real_files.py",
                        "--repo-id",
                        self.repo_id,
                        "--local-dir",
                        temp_dir,
                        "--delete-backslash-paths",
                        "--backslash-manifest",
                        str(manifest_path),
                    ],
                ),
                patch.object(guard_config, "token_from_env", return_value="token"),
                patch.object(cleanup, "preview_backslash_paths") as preview,
                patch.object(client, "write_file") as write_file,
            ):
                cli.main()
            preview.assert_called_once()
            write_file.assert_not_called()

    def test_confirmation_cli_requires_the_approved_manifest_digest(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path, _manifest_digest = self.write_manifest(temp_dir)
            with (
                patch.object(
                    sys,
                    "argv",
                    [
                        "upload_real_files.py",
                        "--repo-id",
                        self.repo_id,
                        "--delete-backslash-paths",
                        "--confirm-delete-backslash-paths",
                        "--backslash-manifest",
                        str(manifest_path),
                    ],
                ),
                patch.object(guard_config, "token_from_env") as token_from_env,
                patch.object(cleanup, "confirm_backslash_manifest") as confirm,
                redirect_stderr(io.StringIO()),
            ):
                with self.assertRaises(SystemExit):
                    cli.main()
            token_from_env.assert_not_called()
            confirm.assert_not_called()

    def test_confirmation_mode_consumes_manifest_without_local_upload_input(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path, manifest_digest = self.write_manifest(temp_dir)
            with (
                patch.object(
                    sys,
                    "argv",
                    [
                        "upload_real_files.py",
                        "--repo-id",
                        self.repo_id,
                        "--delete-backslash-paths",
                        "--confirm-delete-backslash-paths",
                        "--backslash-manifest",
                        str(manifest_path),
                        "--backslash-manifest-sha256",
                        manifest_digest,
                    ],
                ),
                patch.object(guard_config, "token_from_env", return_value="token"),
                patch.object(cleanup, "confirm_backslash_manifest") as confirm,
                patch.object(snapshot, "iter_files") as iter_files,
                patch.object(client, "write_file") as write_file,
            ):
                cli.main()
            confirm.assert_called_once_with(
                self.repo_id, "token", manifest_path, manifest_digest, False
            )
            iter_files.assert_not_called()
            write_file.assert_not_called()

    def test_prefix_preview_binds_paths_and_shas_without_deleting(self) -> None:
        candidates = [
            {"path": "data/a.jsonl", "sha": "sha-a"},
            {"path": "data/nested/b.jsonl", "sha": "sha-b"},
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path = Path(temp_dir) / "prefix.json"
            with (
                patch.object(cleanup, "discover_prefix_paths", return_value=candidates) as discover,
                patch.object(client, "request_json") as request_json,
                redirect_stdout(io.StringIO()) as output,
            ):
                cleanup.preview_delete_prefix(self.repo_id, "token", "data/", manifest_path)

            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
            self.assertEqual("delete-prefix", payload["operation"])
            self.assertEqual("data", payload["prefix"])
            self.assertEqual(candidates, payload["entries"])
            self.assertIn(f"PREFIX_MANIFEST_SHA256\t{digest}", output.getvalue())
            discover.assert_called_once_with(self.repo_id, "token", "data")
            request_json.assert_not_called()

    def test_prefix_confirmation_uses_only_manifest_entries(self) -> None:
        entries = [
            {"path": "data/a.jsonl", "sha": "sha-a"},
            {"path": "data/b.jsonl", "sha": "sha-b"},
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path, digest = self.write_prefix_manifest(temp_dir, entries=entries)
            with (
                patch.object(
                    client, "get_contents", side_effect=[{"sha": "sha-a"}, {"sha": "sha-b"}]
                ),
                patch.object(cleanup, "discover_prefix_paths") as discover,
                patch.object(client, "request_json") as request_json,
                redirect_stdout(io.StringIO()),
            ):
                cleanup.confirm_delete_prefix_manifest(
                    self.repo_id,
                    "token",
                    "data/",
                    manifest_path,
                    digest,
                    dry_run=False,
                )

            discover.assert_not_called()
            self.assertEqual(2, request_json.call_count)
            deleted_urls = [call.args[1] for call in request_json.call_args_list]
            self.assertEqual(
                [
                    client.api_url(self.repo_id, "data/a.jsonl"),
                    client.api_url(self.repo_id, "data/b.jsonl"),
                ],
                deleted_urls,
            )

    def test_prefix_confirmation_rejects_changed_sha_before_any_delete(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path, digest = self.write_prefix_manifest(temp_dir)
            with (
                patch.object(client, "get_contents", return_value={"sha": "replacement-sha"}),
                patch.object(client, "request_json") as request_json,
                redirect_stderr(io.StringIO()),
            ):
                with self.assertRaises(GuardError):
                    cleanup.confirm_delete_prefix_manifest(
                        self.repo_id,
                        "token",
                        "data/",
                        manifest_path,
                        digest,
                        dry_run=False,
                    )
            request_json.assert_not_called()

    def test_prefix_confirmation_can_resume_after_partial_failure(self) -> None:
        entries = [
            {"path": "data/a.jsonl", "sha": "sha-a"},
            {"path": "data/b.jsonl", "sha": "sha-b"},
            {"path": "data/c.jsonl", "sha": "sha-c"},
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path, digest = self.write_prefix_manifest(temp_dir, entries=entries)
            with (
                patch.object(
                    client, "get_contents", side_effect=[{"sha": item["sha"]} for item in entries]
                ),
                patch.object(
                    client,
                    "request_json",
                    side_effect=[{}, RuntimeError("temporary network failure")],
                ) as first,
                redirect_stdout(io.StringIO()),
            ):
                with self.assertRaisesRegex(RuntimeError, "temporary network failure"):
                    cleanup.confirm_delete_prefix_manifest(
                        self.repo_id,
                        "token",
                        "data/",
                        manifest_path,
                        digest,
                        dry_run=False,
                    )
            self.assertEqual(2, first.call_count)

            with (
                patch.object(
                    client, "get_contents", side_effect=[None, {"sha": "sha-b"}, {"sha": "sha-c"}]
                ),
                patch.object(client, "request_json") as retry,
                redirect_stdout(io.StringIO()) as output,
            ):
                cleanup.confirm_delete_prefix_manifest(
                    self.repo_id,
                    "token",
                    "data/",
                    manifest_path,
                    digest,
                    dry_run=False,
                )
            self.assertIn("ALREADY_DELETED\tdata/a.jsonl", output.getvalue())
            self.assertEqual(2, retry.call_count)

    def test_prefix_confirmation_cli_requires_approved_digest(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_path, _digest = self.write_prefix_manifest(temp_dir)
            with (
                patch.object(
                    sys,
                    "argv",
                    [
                        "upload_real_files.py",
                        "--repo-id",
                        self.repo_id,
                        "--delete-prefix",
                        "data/",
                        "--confirm-delete",
                        "--delete-prefix-manifest",
                        str(manifest_path),
                    ],
                ),
                patch.object(guard_config, "token_from_env") as token_from_env,
                redirect_stderr(io.StringIO()),
            ):
                with self.assertRaises(SystemExit):
                    cli.main()
            token_from_env.assert_not_called()


if __name__ == "__main__":
    unittest.main()
