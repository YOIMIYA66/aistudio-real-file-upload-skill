"""Every repository identifier and repository-path rejection stays a usage error."""

from __future__ import annotations

import pytest

from aistudio_dataset_guard import paths
from aistudio_dataset_guard.exceptions import UsageError

INVALID_REPO_IDS = [
    "",
    "   ",
    "owner",
    "owner/repo/extra",
    "owner\\repo",
    "/owner/repo",
    "../repo",
    "owner/..",
    "owner/./repo",
    "owner/re po",
    "own\ner/repo",
]

INVALID_REPO_PATHS = [
    "/abs.jsonl",
    "\\abs.jsonl",
    "//server/share.jsonl",
    "C:/drive.jsonl",
    "C:\\drive.jsonl",
    "a//b.jsonl",
    "a/./b.jsonl",
    "a/../b.jsonl",
    "..",
    "trailing/",
    "bad\x00path",
]

INVALID_EXACT_PATHS = [
    "trailing/",
    "a/../b.jsonl",
    "/abs.jsonl",
]


@pytest.mark.parametrize("value", INVALID_REPO_IDS)
def test_repo_id_rejections(value: str) -> None:
    with pytest.raises(UsageError):
        paths.normalize_repo_id(value)


@pytest.mark.parametrize("value", INVALID_REPO_PATHS)
def test_repo_path_rejections(value: str) -> None:
    with pytest.raises(UsageError):
        paths.normalize_repo_path(value)


@pytest.mark.parametrize("value", INVALID_EXACT_PATHS)
def test_exact_path_rejections(value: str) -> None:
    with pytest.raises(UsageError):
        paths.validate_exact_repo_path(value)


def test_repo_id_is_trimmed_and_preserved() -> None:
    assert paths.normalize_repo_id(" Owner/repo ") == "Owner/repo"


def test_repo_path_normalizes_backslashes() -> None:
    assert paths.normalize_repo_path("nested\\train.jsonl") == "nested/train.jsonl"


def test_prefix_allows_one_trailing_separator() -> None:
    assert paths.normalize_repo_prefix("data/") == "data"
    assert paths.normalize_repo_prefix("data") == "data"


@pytest.mark.parametrize("value", ["/data", "\\data", "//host/data", "C:/data", "data/../other"])
def test_prefix_rejections(value: str) -> None:
    with pytest.raises(UsageError):
        paths.normalize_repo_prefix(value)


def test_empty_path_is_left_to_callers_to_reject() -> None:
    assert paths.normalize_repo_path("") == ""


def test_exact_path_preserves_literal_backslashes() -> None:
    assert paths.validate_exact_repo_path("nested\\train.jsonl") == "nested\\train.jsonl"
