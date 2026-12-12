# Security Policy

## Supported Versions

Security fixes are provided for the latest minor release on the `main` branch.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities (such as token leakage, manifest bypasses, path traversal, or `.gitattributes` tampering).

Instead, use GitHub's **Private Vulnerability Reporting** ("Report a vulnerability" under the repository's **Security** tab) or contact the maintainer privately with:

- A clear description of the issue and affected command/module.
- Minimal reproduction steps or a synthetic test fixture (never include live tokens or real PII).
- Any suggested fix or mitigation.

## Built-in Security & Integrity Guarantees

`aistudio-dataset-guard` enforces several defense-in-depth controls by default:

1. **Token Isolation & Redaction**: `AISTUDIO_ACCESS_TOKEN` is read only from the process environment (or explicit SDK constructor argument) and registered with the output redactor so it is never leaked to stdout, stderr, JSON `errors`, or generated reports.
2. **TOCTOU Snapshot Isolation**: Local upload sources are validated (rejecting symlinks and path escapes) and snapshotted into a private `SpooledTemporaryFile` before remote writes begin.
3. **SHA-256 Manifest Authorization**: Destructive deletions (`clean --prefix`, `clean --backslash`) and `.gitattributes` LFS-rule edits require a two-phase preview → explicit SHA-256 manifest digest confirmation bound to exact remote object SHAs.
4. **Pre-Upload Secret & PII Scanning**: `aistudio-guard scan` and `aistudio-guard audit` detect leaked API keys, tokens, emails, phone numbers, and checksum-validated China 18-digit IDs prior to upload.
