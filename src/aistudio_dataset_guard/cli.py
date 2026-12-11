"""Command-line interface: legacy flag mode plus guarded subcommands."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from . import (
    __version__,
    cleanup,
    client,
    config,
    lfs,
    models,
    paths,
    reporters,
    snapshot,
    verifier,
)
from .exceptions import (
    GuardError,
    PreflightError,
    RemoteError,
    UsageError,
    VerificationError,
    die,
)

local_sources = snapshot


def _build_legacy_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Upload real files to AI Studio dataset Git repositories."
    )
    parser.add_argument(
        "--repo-id", required=True, help="AI Studio dataset repo_id, for example Owner/repo_name"
    )
    group = parser.add_mutually_exclusive_group(required=False)
    group.add_argument("--local-dir", help="Local directory to upload recursively")
    group.add_argument("--local-file", help="Single local file to upload")
    parser.add_argument("--path-in-repo", help="Target repo file path for --local-file")
    parser.add_argument(
        "--overwrite-existing",
        action="store_true",
        help="Explicitly allow replacing upload targets that already exist",
    )
    parser.add_argument(
        "--expected-remote-sha",
        help="For --local-file overwrite, require the target to have this exact SHA",
    )
    parser.add_argument(
        "--delete-prefix",
        help="Delete files under this repository prefix using an authorization manifest",
    )
    parser.add_argument(
        "--confirm-delete",
        action="store_true",
        help="Confirm deletion from --delete-prefix-manifest",
    )
    parser.add_argument(
        "--delete-prefix-manifest",
        help="Manifest written during prefix preview and consumed during confirmation",
    )
    parser.add_argument(
        "--delete-prefix-manifest-sha256",
        help="SHA-256 digest explicitly approved from prefix preview output",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate targets and confirmations without writing to the remote repository",
    )
    parser.add_argument(
        "--remove-lfs-rules",
        action="store_true",
        help="Detect LFS rules for uploaded training-data extensions; changing .gitattributes requires explicit confirmation",
    )
    parser.add_argument(
        "--confirm-lfs-rule-change",
        action="store_true",
        help="Authorize the displayed .gitattributes LFS-rule removal",
    )
    parser.add_argument(
        "--expected-gitattributes-sha",
        help="Bind --confirm-lfs-rule-change to the approved .gitattributes SHA",
    )
    parser.add_argument(
        "--lfs-rule-manifest",
        help="Unique manifest written during LFS-rule preview and consumed during confirmation",
    )
    parser.add_argument(
        "--lfs-rule-manifest-sha256",
        help="SHA-256 digest explicitly approved from LFS-rule preview output",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Verify remote sizes, is_lfs and pointer content after upload",
    )
    parser.add_argument(
        "--delete-backslash-paths",
        action="store_true",
        help="Preview exact mistaken repo paths containing backslashes",
    )
    parser.add_argument(
        "--confirm-delete-backslash-paths",
        action="store_true",
        help="Delete only path/SHA pairs in --backslash-manifest; requires --delete-backslash-paths",
    )
    parser.add_argument(
        "--backslash-manifest",
        help="Manifest written during preview and consumed unchanged during confirmation",
    )
    parser.add_argument(
        "--backslash-manifest-sha256",
        help="SHA-256 digest explicitly approved from the preview output",
    )
    parser.add_argument(
        "--extensions",
        default=None,
        help="Explicit comma-separated LFS extensions; default derives only from files in this upload",
    )
    return parser


def _run_legacy(args: argparse.Namespace) -> None:

    paths.normalize_repo_id(args.repo_id)
    if args.path_in_repo is not None:
        paths.normalize_repo_path(args.path_in_repo)
    if args.delete_prefix is not None:
        paths.normalize_repo_prefix(args.delete_prefix)

    if args.expected_remote_sha and not args.overwrite_existing:
        die("--expected-remote-sha requires --overwrite-existing.", error=UsageError)
    if args.expected_remote_sha and not args.local_file:
        die("--expected-remote-sha is supported only with --local-file.", error=UsageError)
    if args.confirm_lfs_rule_change and not args.remove_lfs_rules:
        die("--confirm-lfs-rule-change requires --remove-lfs-rules.", error=UsageError)
    if args.expected_gitattributes_sha and not args.confirm_lfs_rule_change:
        die("--expected-gitattributes-sha requires --confirm-lfs-rule-change.", error=UsageError)
    if args.confirm_lfs_rule_change and not args.expected_gitattributes_sha:
        die("--confirm-lfs-rule-change requires --expected-gitattributes-sha.", error=UsageError)
    if args.remove_lfs_rules and not args.lfs_rule_manifest:
        die("--remove-lfs-rules requires --lfs-rule-manifest.", error=UsageError)
    if args.confirm_lfs_rule_change and not args.lfs_rule_manifest_sha256:
        die("--confirm-lfs-rule-change requires --lfs-rule-manifest-sha256.", error=UsageError)
    if args.lfs_rule_manifest_sha256 and not args.confirm_lfs_rule_change:
        die(
            "--lfs-rule-manifest-sha256 is valid only with --confirm-lfs-rule-change.",
            error=UsageError,
        )
    if (args.lfs_rule_manifest or args.lfs_rule_manifest_sha256) and not args.remove_lfs_rules:
        die("LFS-rule manifest options require --remove-lfs-rules.", error=UsageError)

    if args.confirm_delete and not args.delete_prefix:
        die("--confirm-delete requires --delete-prefix.", error=UsageError)
    if args.delete_prefix:
        if not args.delete_prefix_manifest:
            die("--delete-prefix requires --delete-prefix-manifest.", error=UsageError)
        if args.confirm_delete and not args.delete_prefix_manifest_sha256:
            die("--confirm-delete requires --delete-prefix-manifest-sha256.", error=UsageError)
        if args.delete_prefix_manifest_sha256 and not args.confirm_delete:
            die(
                "--delete-prefix-manifest-sha256 is valid only with --confirm-delete.",
                error=UsageError,
            )
        if (
            args.local_dir
            or args.local_file
            or args.path_in_repo
            or args.remove_lfs_rules
            or args.confirm_lfs_rule_change
            or args.expected_gitattributes_sha
            or args.lfs_rule_manifest
            or args.lfs_rule_manifest_sha256
            or args.verify
            or args.overwrite_existing
            or args.expected_remote_sha
        ):
            die(
                "Prefix deletion is a separate mode; do not combine it with upload options.",
                error=UsageError,
            )
    elif args.delete_prefix_manifest or args.delete_prefix_manifest_sha256:
        die("Prefix manifest options require --delete-prefix.", error=UsageError)

    if args.confirm_delete_backslash_paths and not args.delete_backslash_paths:
        die("--confirm-delete-backslash-paths requires --delete-backslash-paths.", error=UsageError)
    if args.delete_backslash_paths and not args.backslash_manifest:
        die("--delete-backslash-paths requires --backslash-manifest.", error=UsageError)
    if args.confirm_delete_backslash_paths and not args.backslash_manifest_sha256:
        die(
            "--confirm-delete-backslash-paths requires --backslash-manifest-sha256.",
            error=UsageError,
        )
    if args.backslash_manifest_sha256 and not args.confirm_delete_backslash_paths:
        die(
            "--backslash-manifest-sha256 is valid only with --confirm-delete-backslash-paths.",
            error=UsageError,
        )
    if (
        args.delete_backslash_paths
        and not args.confirm_delete_backslash_paths
        and not args.local_dir
    ):
        die("Backslash-path preview requires --local-dir.", error=UsageError)
    if args.confirm_delete_backslash_paths and (
        args.local_dir or args.local_file or args.path_in_repo
    ):
        die(
            "Backslash-path confirmation consumes only --backslash-manifest; do not provide local upload inputs.",
            error=UsageError,
        )
    if args.delete_backslash_paths and args.delete_prefix:
        die("Backslash-path cleanup cannot be combined with --delete-prefix.", error=UsageError)
    if args.delete_backslash_paths and (
        args.remove_lfs_rules
        or args.confirm_lfs_rule_change
        or args.expected_gitattributes_sha
        or args.lfs_rule_manifest
        or args.lfs_rule_manifest_sha256
        or args.verify
        or args.overwrite_existing
        or args.expected_remote_sha
    ):
        die(
            "Backslash-path cleanup is a separate mode; do not combine it with upload options.",
            error=UsageError,
        )

    # Validate all local source identity before credential access or any request.
    root: Path | None = None
    files: list[tuple[Path, str]] | None = None
    local_inputs_required = not args.delete_prefix and not (
        args.delete_backslash_paths and args.confirm_delete_backslash_paths
    )
    if local_inputs_required:
        if args.local_dir:
            root = local_sources.validate_local_upload_root(Path(args.local_dir))
            files = local_sources.iter_files(root)
        elif args.local_file:
            local = local_sources.validate_local_upload_file(Path(args.local_file))
            target = paths.normalize_repo_path(args.path_in_repo or local.name)
            if not target:
                die("Upload target path cannot be empty.", error=UsageError)
            files = [(local, target)]
        else:
            die("Provide --local-dir, --local-file, or --delete-prefix.", error=UsageError)

    token = config.token_from_env()

    if args.delete_prefix:
        manifest_path = Path(args.delete_prefix_manifest)
        if args.confirm_delete:
            cleanup.confirm_delete_prefix_manifest(
                args.repo_id,
                token,
                args.delete_prefix,
                manifest_path,
                args.delete_prefix_manifest_sha256,
                args.dry_run,
            )
        else:
            cleanup.preview_delete_prefix(args.repo_id, token, args.delete_prefix, manifest_path)
        return

    if args.delete_backslash_paths and args.confirm_delete_backslash_paths:
        cleanup.confirm_backslash_manifest(
            args.repo_id,
            token,
            Path(args.backslash_manifest),
            args.backslash_manifest_sha256,
            args.dry_run,
        )
        return

    if files is None:
        die("Internal error: local upload inputs were not prepared.")

    if args.delete_backslash_paths:
        if root is None:
            die("Backslash-path preview requires a validated local directory.", error=UsageError)
        cleanup.preview_backslash_paths(
            args.repo_id, token, root, files, Path(args.backslash_manifest)
        )
        return

    authorized_targets = verifier.preflight_upload_targets(
        args.repo_id,
        token,
        files,
        overwrite_existing=args.overwrite_existing,
        expected_remote_sha=args.expected_remote_sha,
    )
    extensions = local_sources.upload_extensions(files, args.extensions)

    # Freeze the entire bound upload set before any configuration or file write.
    # Spill larger sets to a private temporary file instead of retaining all bytes
    # in memory. Later local saves cannot alter the bytes that were validated.
    upload_sizes: dict[str, int] = {}
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as snapshot:
        if not args.dry_run:
            for local_path, repo_path in files:
                data = local_path.read_bytes()
                snapshot.write(data)
                upload_sizes[repo_path] = len(data)
                del data
            snapshot.seek(0)

        if args.remove_lfs_rules:
            removed = lfs.remove_lfs_rules(
                args.repo_id,
                token,
                extensions,
                manifest_path=Path(args.lfs_rule_manifest),
                manifest_sha256=args.lfs_rule_manifest_sha256,
                confirm=args.confirm_lfs_rule_change,
                expected_gitattributes_sha=args.expected_gitattributes_sha,
                dry_run=args.dry_run,
            )
            rule_action = "WOULD_REMOVE_LFS_RULE" if args.dry_run else "REMOVED_LFS_RULE"
            for line in removed:
                reporters.line(f"{rule_action}\t{line}")

        if args.dry_run:
            for _local_path, repo_path in files:
                reporters.line(f"WOULD_UPLOAD\t{repo_path}")
            return

        for _local_path, repo_path in files:
            data = snapshot.read(upload_sizes[repo_path])
            client.write_file(
                args.repo_id,
                repo_path,
                data,
                token,
                f"upload real file {repo_path}",
                authorized_remote_sha=authorized_targets[repo_path],
            )
            reporters.line(f"UPLOADED\t{repo_path}\t{len(data)} bytes")
            del data

    failures = 0
    if args.verify:
        for local_path, repo_path in files:
            if not verifier.verify_file(
                args.repo_id, local_path, repo_path, token, expected_size=upload_sizes[repo_path]
            ):
                failures += 1
        if not lfs.verify_lfs_rules(args.repo_id, token, extensions):
            failures += 1

    if failures:
        die(f"Verification failed for {failures} check(s).", error=VerificationError)


SUBCOMMANDS = ("check", "upload", "verify", "clean", "doctor")


def _emit_report(code: int, category: str | None = None, message: str | None = None) -> None:
    """Print the machine-readable report when ``--json`` is active."""

    if not reporters.json_mode():
        return
    report = models.Report(
        tool="aistudio-dataset-guard",
        version=__version__,
        status="ok" if code == 0 else "error",
        code=code,
        category=category,
        errors=[message] if message else [],
        artifacts=reporters.artifacts(),
        digests=reporters.digests(),
        events=reporters.events(),
    )
    print(json.dumps(report.as_dict(), ensure_ascii=False, sort_keys=True))


def _collect_files(path: str, path_in_repo: str | None) -> list[tuple[Path, str]]:
    """Bind local sources and pair them with their repository paths."""

    candidate = Path(path)
    if candidate.is_dir():
        return snapshot.iter_files(candidate)
    local = snapshot.validate_local_upload_file(candidate)
    target = paths.normalize_repo_path(path_in_repo or local.name)
    if not target:
        die("Upload target path cannot be empty.", error=UsageError)
    return [(local, target)]


def _cmd_upload(rest: list[str]) -> None:
    """Guarded upload of one local directory or file."""

    parser = argparse.ArgumentParser(
        prog="aistudio-guard upload",
        description="Preflight, snapshot, upload and verify real dataset files.",
    )
    parser.add_argument("path", help="Local directory or file to upload")
    parser.add_argument(
        "--repo-id", required=True, help="AI Studio dataset repo_id, for example Owner/repo"
    )
    parser.add_argument("--path-in-repo", help="Target repo file path for a single file")
    parser.add_argument("--overwrite-existing", action="store_true")
    parser.add_argument("--expected-remote-sha")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--remove-lfs-rules", action="store_true")
    parser.add_argument("--confirm-lfs-rule-change", action="store_true")
    parser.add_argument("--expected-gitattributes-sha")
    parser.add_argument("--lfs-rule-manifest")
    parser.add_argument("--lfs-rule-manifest-sha256")
    parser.add_argument("--extensions")
    args = parser.parse_args(rest)

    legacy = ["--repo-id", args.repo_id]
    if Path(args.path).is_dir():
        legacy += ["--local-dir", args.path]
    else:
        legacy += ["--local-file", args.path]
    for flag, value in (
        ("--path-in-repo", args.path_in_repo),
        ("--expected-remote-sha", args.expected_remote_sha),
        ("--expected-gitattributes-sha", args.expected_gitattributes_sha),
        ("--lfs-rule-manifest", args.lfs_rule_manifest),
        ("--lfs-rule-manifest-sha256", args.lfs_rule_manifest_sha256),
        ("--extensions", args.extensions),
    ):
        if value:
            legacy += [flag, value]
    for flag, enabled in (
        ("--overwrite-existing", args.overwrite_existing),
        ("--verify", args.verify),
        ("--dry-run", args.dry_run),
        ("--remove-lfs-rules", args.remove_lfs_rules),
        ("--confirm-lfs-rule-change", args.confirm_lfs_rule_change),
    ):
        if enabled:
            legacy.append(flag)
    _run_legacy(_build_legacy_parser().parse_args(legacy))


def _cmd_check(rest: list[str]) -> None:
    """Read-only preflight: local pointers, remote LFS rules and target conflicts."""

    parser = argparse.ArgumentParser(
        prog="aistudio-guard check",
        description="Read-only preflight; never writes to the remote repository.",
    )
    parser.add_argument("path", help="Local directory or file to inspect")
    parser.add_argument(
        "--repo-id", help="Optional repository for remote conflict and LFS-rule checks"
    )
    parser.add_argument("--path-in-repo")
    parser.add_argument("--extensions")
    args = parser.parse_args(rest)

    files = _collect_files(args.path, args.path_in_repo)
    findings: list[str] = []
    for local_path, repo_path in files:
        with local_path.open("rb") as handle:
            head = handle.read(512)
        if lfs.is_lfs_pointer(head.decode("utf-8", errors="replace")):
            findings.append(f"local file looks like a Git LFS pointer: {repo_path}")
    reporters.line(f"CHECK_LOCAL\t{len(files)} file(s)")

    if args.repo_id:
        token = config.token_from_env()
        extensions = snapshot.upload_extensions(files, args.extensions)
        info = client.get_contents(args.repo_id, ".gitattributes", token)
        text = client.decode_inline_content(info if isinstance(info, dict) else None)
        for line in text.splitlines():
            for extension in extensions:
                if line.startswith(f"*{extension} ") and "filter=lfs" in line:
                    findings.append(f"remote .gitattributes keeps an LFS rule: {line.strip()}")
        for _local_path, repo_path in files:
            current = client.get_contents(args.repo_id, repo_path, token)
            if current is not None:
                sha = current.get("sha") if isinstance(current, dict) else None
                findings.append(f"remote target already exists: {repo_path} (sha={sha})")

    for finding in findings:
        reporters.line(f"CHECK_FINDING\t{finding}")
    if findings:
        die(f"Preflight found {len(findings)} issue(s).", error=PreflightError)
    reporters.line("CHECK_OK\tno findings")


def _cmd_verify(rest: list[str]) -> None:
    """Post-hoc audit of remote files against local sources."""

    parser = argparse.ArgumentParser(
        prog="aistudio-guard verify",
        description="Verify remote sizes, is_lfs flags and pointer content without uploading.",
    )
    parser.add_argument("path", help="Local directory or file that was uploaded")
    parser.add_argument("--repo-id", required=True)
    parser.add_argument("--path-in-repo")
    parser.add_argument("--extensions")
    args = parser.parse_args(rest)

    files = _collect_files(args.path, args.path_in_repo)
    token = config.token_from_env()
    extensions = snapshot.upload_extensions(files, args.extensions)
    failures = 0
    for local_path, repo_path in files:
        if not verifier.verify_file(args.repo_id, local_path, repo_path, token):
            failures += 1
    if not lfs.verify_lfs_rules(args.repo_id, token, extensions):
        failures += 1
    if failures:
        die(f"Verification failed for {failures} check(s).", error=VerificationError)


def _cmd_clean(rest: list[str]) -> None:
    """Manifest-authorized remote cleanup; deletion requires --apply."""

    parser = argparse.ArgumentParser(
        prog="aistudio-guard clean",
        description="Preview, validate or apply a manifest-authorized remote cleanup.",
    )
    parser.add_argument("--repo-id", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prefix", help="Delete files under this repository prefix")
    mode.add_argument("--backslash", action="store_true", help="Clean mistaken backslash paths")
    parser.add_argument("--manifest", required=True, help="Manifest written during preview")
    parser.add_argument("--manifest-sha256", help="Approved manifest digest")
    parser.add_argument(
        "--apply", action="store_true", help="Execute deletions; default only validates"
    )
    parser.add_argument("--local-dir", help="Required to preview --backslash candidates")
    args = parser.parse_args(rest)

    token = config.token_from_env()
    manifest = Path(args.manifest)

    if args.prefix:
        if args.apply:
            if not args.manifest_sha256:
                die("--apply requires --manifest-sha256.", error=UsageError)
            cleanup.confirm_delete_prefix_manifest(
                args.repo_id, token, args.prefix, manifest, args.manifest_sha256, dry_run=False
            )
        elif manifest.exists():
            if not args.manifest_sha256:
                die("Validating an existing manifest requires --manifest-sha256.", error=UsageError)
            cleanup.confirm_delete_prefix_manifest(
                args.repo_id, token, args.prefix, manifest, args.manifest_sha256, dry_run=True
            )
        else:
            cleanup.preview_delete_prefix(args.repo_id, token, args.prefix, manifest)
        return

    if args.apply:
        if not args.manifest_sha256:
            die("--apply requires --manifest-sha256.", error=UsageError)
        cleanup.confirm_backslash_manifest(
            args.repo_id, token, manifest, args.manifest_sha256, dry_run=False
        )
    elif manifest.exists():
        if not args.manifest_sha256:
            die("Validating an existing manifest requires --manifest-sha256.", error=UsageError)
        cleanup.confirm_backslash_manifest(
            args.repo_id, token, manifest, args.manifest_sha256, dry_run=True
        )
    else:
        if not args.local_dir:
            die("Backslash preview requires --local-dir.", error=UsageError)
        root = snapshot.validate_local_upload_root(Path(args.local_dir))
        files = snapshot.iter_files(root)
        cleanup.preview_backslash_paths(args.repo_id, token, root, files, manifest)


def _cmd_doctor(rest: list[str]) -> None:
    """Environment self-check: interpreter, dependency, token and endpoint."""

    parser = argparse.ArgumentParser(prog="aistudio-guard doctor")
    parser.parse_args(rest)

    reporters.line(f"DOCTOR\tpython\t{sys.version.split()[0]}")
    reporters.line(f"DOCTOR\trequests\t{client.requests.__version__}")
    token = os.environ.get(config.TOKEN_ENV, "").strip()
    if token:
        reporters.register_secret(token)
    reporters.line(f"DOCTOR\ttoken\t{'present' if token else 'missing'}")
    try:
        response = client.requests.get(client.GIT_BASE_URL, timeout=10)
    except Exception as exc:  # noqa: BLE001 - doctor reports any transport failure
        die(f"Cannot reach {client.GIT_BASE_URL}: {exc}", error=RemoteError)
    reporters.line(f"DOCTOR\tendpoint\tHTTP {response.status_code}")
    reporters.line("DOCTOR_OK\tall checks passed")


def _dispatch(name: str, rest: list[str]) -> None:
    handlers = {
        "check": _cmd_check,
        "upload": _cmd_upload,
        "verify": _cmd_verify,
        "clean": _cmd_clean,
        "doctor": _cmd_doctor,
    }
    handlers[name](rest)


def main(argv: list[str] | None = None) -> None:
    """Entry point: dispatch a subcommand or the legacy flag interface."""

    raw = list(sys.argv[1:] if argv is None else argv)
    json_mode = "--json" in raw
    if json_mode:
        raw = [item for item in raw if item != "--json"]
    reporters.set_json_mode(json_mode)

    if raw and raw[0] in ("--version", "-V"):
        reporters.line(f"aistudio-dataset-guard {__version__}")
        _emit_report(0)
        return

    code = 0
    category: str | None = None
    message: str | None = None
    try:
        if raw and raw[0] in SUBCOMMANDS:
            _dispatch(raw[0], raw[1:])
        elif not raw:
            _build_legacy_parser().print_help(sys.stderr)
            message = "no arguments provided"
            reporters.error(message)
            code = UsageError.exit_code
            category = UsageError.category
        else:
            _run_legacy(_build_legacy_parser().parse_args(raw))
    except GuardError as exc:
        code = exc.exit_code
        category = exc.category
        message = str(exc)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else UsageError.exit_code
        _emit_report(code, UsageError.category, "invalid arguments")
        raise
    _emit_report(code, category, message)
    if code:
        raise SystemExit(code)
