## Summary

<!-- Describe what this PR changes and why. -->

## Checklist

- [ ] No new runtime dependencies added beyond `requests`
- [ ] Backward compatible with legacy flags, TAB protocol, and exit codes
- [ ] `ruff check src tests` passes
- [ ] `python -m mypy` (`strict = true`) passes
- [ ] `pytest --cov=aistudio_dataset_guard` passes (including Windows-safe `\n` test fixtures)
- [ ] Docs (`README.md`, `README_EN.md`, `SKILL.md`, `CHANGELOG.md`) updated if user-facing behavior changed
