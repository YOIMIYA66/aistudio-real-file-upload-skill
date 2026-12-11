"""Idempotent reads retry transient failures; writes never retry."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest

from aistudio_dataset_guard import client
from aistudio_dataset_guard.exceptions import RemoteError


class FakeResponse:
    def __init__(self, status_code: int, payload: Any = None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self) -> Any:
        return self._payload


def test_get_retries_transient_status_then_succeeds() -> None:
    responses = [FakeResponse(503), FakeResponse(500), FakeResponse(200, {"sha": "ok"})]
    with (
        patch.object(client.requests, "get", side_effect=responses) as get,
        patch.object(client.time, "sleep") as sleep,
    ):
        result = client.get_contents("Owner/repo", "train.jsonl", "token")
    assert result == {"sha": "ok"}
    assert get.call_count == 3
    assert sleep.call_count == 2


def test_get_returns_none_for_missing_path_without_retry() -> None:
    with (
        patch.object(client.requests, "get", return_value=FakeResponse(404)) as get,
        patch.object(client.time, "sleep") as sleep,
    ):
        assert client.get_contents("Owner/repo", "absent.jsonl", "token") is None
    assert get.call_count == 1
    sleep.assert_not_called()


def test_get_gives_up_after_bounded_attempts() -> None:
    with (
        patch.object(client.requests, "get", return_value=FakeResponse(503, text="busy")) as get,
        patch.object(client.time, "sleep"),
    ):
        with pytest.raises(RemoteError):
            client.get_contents("Owner/repo", "train.jsonl", "token")
    assert get.call_count == client.MAX_GET_ATTEMPTS


def test_get_retries_transport_errors() -> None:
    error = client.requests.RequestException("connection reset")
    responses = [error, FakeResponse(200, {"sha": "ok"})]
    with (
        patch.object(client.requests, "get", side_effect=responses) as get,
        patch.object(client.time, "sleep"),
    ):
        assert client.get_contents("Owner/repo", "train.jsonl", "token") == {"sha": "ok"}
    assert get.call_count == 2


def test_writes_are_never_retried() -> None:
    with patch.object(
        client.requests, "request", return_value=FakeResponse(503, text="busy")
    ) as request:
        with pytest.raises(RemoteError):
            client.request_json("PUT", "https://example.invalid", "token", json={})
    assert request.call_count == 1
