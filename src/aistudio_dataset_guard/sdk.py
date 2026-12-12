"""Public Python SDK for programmatic use of aistudio-dataset-guard."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import client, config, ignore, inspector, lfs, models, paths, receipt, reporters, snapshot
from .exceptions import PreflightError, UsageError, VerificationError, die


class GuardClient:
    """High-level, ergonomic client for guarded AI Studio dataset operations."""

    def __init__(
        self,
        repo_id: str | None = None,
        token: str | None = None,
        *,
        branch: str | None = None,
        workers: int | None = None,
        exclude: list[str] | None = None,
        config_dir: str | Path | None = None,
    ) -> None:
        proj = ignore.load_project_config(Path(config_dir) if config_dir else None)
        resolved_repo = repo_id or proj.repo_id
        if not resolved_repo:
            die("repo_id is required (pass it directly or set repo_id in .aistudio-guard.toml).", error=UsageError)
        self.repo_id = paths.normalize_repo_id(resolved_repo)
        self._explicit_token = token.strip() if token else None
        if self._explicit_token:
            reporters.register_secret(self._explicit_token)
        self.branch = branch or proj.branch or config.default_branch()
        self.workers = max(1, workers or proj.workers or config.DEFAULT_WORKERS)
        self.exclude = list(proj.ignore) + list(exclude or [])

    def _token(self) -> str:
        return self._explicit_token or config.token_from_env()

    def _collect(
        self, path: str | Path, path_in_repo: str | None = None
    ) -> list[tuple[Path, str]]:
        candidate = Path(path)
        if candidate.exists() and not candidate.is_symlink() and candidate.is_dir():
            root = snapshot.validate_local_upload_root(candidate)
            files = snapshot.iter_files(root)
            patterns = self.exclude + ignore.load_guardignore(root)
            kept, _ignored = ignore.filter_files(files, patterns)
            return kept
        local = snapshot.validate_local_upload_file(candidate)
        target = paths.normalize_repo_path(path_in_repo or local.name)
        if not target:
            die("Upload target path cannot be empty.", error=UsageError)
        return [(local, target)]

    def ls(self, prefix: str = "") -> list[dict[str, str]]:
        """List remote repository files and their Git blob SHAs."""

        normalized = paths.normalize_repo_prefix(prefix) if prefix else ""
        token = self._token()
        if self.branch == config.DEFAULT_BRANCH:
            return client.list_repo_file_entries(self.repo_id, token, normalized)
        return client.list_repo_file_entries(self.repo_id, token, normalized, branch=self.branch)

    def check(
        self,
        path: str | Path,
        *,
        path_in_repo: str | None = None,
        deep: bool = False,
        remote: bool = True,
        extensions: str | None = None,
    ) -> list[models.HealthFinding]:
        """Run local (and optionally remote) preflight checks and return findings."""

        files = self._collect(path, path_in_repo)
        findings = inspector.inspect_local_files(files, deep=deep)
        if not remote:
            return findings

        token = self._token()
        exts = snapshot.upload_extensions(files, extensions)
        info = (
            client.get_contents(self.repo_id, ".gitattributes", token)
            if self.branch == config.DEFAULT_BRANCH
            else client.get_contents(self.repo_id, ".gitattributes", token, branch=self.branch)
        )
        text = client.decode_inline_content(info if isinstance(info, dict) else None)
        for line in text.splitlines():
            if lfs.line_matches_lfs_extensions(line, exts):
                findings.append(
                    models.HealthFinding(
                        path=".gitattributes",
                        severity="error",
                        code="remote_lfs_rule",
                        message=f"remote .gitattributes keeps an LFS rule: {line.strip()}",
                    )
                )
        for _local_path, repo_path in files:
            current = (
                client.get_contents(self.repo_id, repo_path, token)
                if self.branch == config.DEFAULT_BRANCH
                else client.get_contents(self.repo_id, repo_path, token, branch=self.branch)
            )
            if current is not None:
                sha = current.get("sha") if isinstance(current, dict) else None
                findings.append(
                    models.HealthFinding(
                        path=repo_path,
                        severity="error",
                        code="remote_exists",
                        message=f"remote target already exists: {repo_path} (sha={sha})",
                    )
                )
        return findings

    def plan_sync(self, local_dir: str | Path) -> models.SyncPlan:
        """Compute a Terraform-style sync plan comparing ``local_dir`` against remote."""

        files = self._collect(local_dir)
        return inspector.build_sync_plan(
            self.repo_id,
            self._token(),
            files,
            branch=self.branch,
            workers=self.workers,
        )

    def verify(
        self,
        path: str | Path,
        *,
        path_in_repo: str | None = None,
        extensions: str | None = None,
    ) -> bool:
        """Verify remote files and .gitattributes without uploading."""

        files = self._collect(path, path_in_repo)
        token = self._token()
        exts = snapshot.upload_extensions(files, extensions)
        failures = inspector.verify_files(
            self.repo_id, files, token, branch=self.branch, workers=self.workers
        )
        if not lfs.verify_lfs_rules(self.repo_id, token, exts, branch=self.branch):
            failures += 1
        if failures:
            die(f"Verification failed for {failures} check(s).", error=VerificationError)
        return True

    def upload(
        self,
        path: str | Path,
        *,
        path_in_repo: str | None = None,
        overwrite_existing: bool = False,
        skip_unchanged: bool = False,
        verify_after: bool = True,
        dry_run: bool = False,
        receipt_path: str | Path | None = None,
    ) -> list[str]:
        """Preflight, snapshot, upload, and optionally verify files. Returns uploaded paths."""

        files = self._collect(path, path_in_repo)
        token = self._token()
        authorized = inspector.preflight_upload_targets(
            self.repo_id,
            token,
            files,
            overwrite_existing=overwrite_existing,
            branch=self.branch,
            workers=self.workers,
            skip_unchanged=skip_unchanged,
        )
        to_upload = [
            (local_path, repo_path)
            for local_path, repo_path in files
            if authorized[repo_path] != inspector.SKIP_UNCHANGED_MARKER
        ]
        if dry_run:
            return [repo_path for _lp, repo_path in to_upload]

        uploaded: list[str] = []
        sizes: dict[str, int] = {}
        statuses: dict[str, str] = {
            repo_path: "skipped"
            for _lp, repo_path in files
            if authorized[repo_path] == inspector.SKIP_UNCHANGED_MARKER
        }
        for local_path, repo_path in to_upload:
            data = local_path.read_bytes()
            sizes[repo_path] = len(data)
            if self.branch == config.DEFAULT_BRANCH:
                client.write_file(
                    self.repo_id,
                    repo_path,
                    data,
                    token,
                    f"upload real file {repo_path}",
                    authorized_remote_sha=authorized[repo_path],
                )
            else:
                client.write_file(
                    self.repo_id,
                    repo_path,
                    data,
                    token,
                    f"upload real file {repo_path}",
                    authorized_remote_sha=authorized[repo_path],
                    branch=self.branch,
                )
            uploaded.append(repo_path)
            statuses[repo_path] = "uploaded"

        if verify_after and to_upload:
            exts = snapshot.upload_extensions(to_upload, None)
            failures = inspector.verify_files(
                self.repo_id,
                to_upload,
                token,
                expected_sizes=sizes,
                branch=self.branch,
                workers=self.workers,
            )
            if not lfs.verify_lfs_rules(self.repo_id, token, exts, branch=self.branch):
                failures += 1
            if failures:
                die(f"Verification failed for {failures} check(s).", error=VerificationError)

        if receipt_path is not None:
            payload = receipt.build_receipt(
                files, repo_id=self.repo_id, branch=self.branch, statuses=statuses
            )
            receipt.write_receipt(Path(receipt_path), payload, force=True)
        return uploaded

    def write_lock(self, local_dir: str | Path, output_path: str | Path, *, force: bool = False) -> tuple[Path, str]:
        """Generate a cryptographic dataset.lock.json for ``local_dir``."""

        files = self._collect(local_dir)
        payload = receipt.build_receipt(files, repo_id=self.repo_id, branch=self.branch)
        return receipt.write_receipt(Path(output_path), payload, force=force)

    def verify_lock(self, local_dir: str | Path, lock_path: str | Path) -> list[dict[str, Any]]:
        """Compare ``local_dir`` against ``lock_path`` and return any drift entries."""

        files = self._collect(local_dir)
        payload = receipt.load_receipt(Path(lock_path))
        return receipt.verify_against_lock(files, payload, lock_file_path=Path(lock_path))

    def verify_remote_lock(self, lock_path: str | Path) -> list[dict[str, Any]]:
        """Compare remote repository Git blob SHAs against ``lock_path`` without downloading."""

        payload = receipt.load_receipt(Path(lock_path))
        return receipt.verify_remote_against_lock(
            self.repo_id, self._token(), payload, branch=self.branch
        )

    def generate_card(self, local_dir: str | Path, *, name: str | None = None) -> str:
        """Render a Markdown Dataset Card for ``local_dir``."""

        return inspector.generate_dataset_card(Path(local_dir), repo_id=self.repo_id, name=name)


__all__ = ["GuardClient", "PreflightError", "VerificationError"]
