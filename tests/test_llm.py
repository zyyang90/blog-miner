"""LLM 客户端测试。"""

from __future__ import annotations

import pytest

from ai_session_miner.extractor.llm import LLMClient, LLMError


class TestRetryableClassification:
    def test_missing_api_key_not_retryable(self) -> None:
        client = LLMClient(api_key="")
        assert not client._is_retryable(LLMError("LLM_API_KEY not set"))

    def test_unknown_error_considered_retryable(self) -> None:
        client = LLMClient(api_key="mock")
        assert client._is_retryable(ConnectionError("reset by peer"))

    def test_auth_error_not_retryable(self) -> None:
        client = LLMClient(api_key="mock")
        assert not client._is_retryable(LLMError("invalid api key"))

    def test_api_status_error_classification(self) -> None:
        """若 openai 可用，验证 4xx 不重试、5xx/429 重试。"""
        try:
            from openai import APIStatusError
        except ImportError:
            pytest.skip("openai not installed")

        class FakeAPIStatusError(APIStatusError):
            def __init__(self, status_code: int, message: str) -> None:
                self.status_code = status_code
                self._message = message

            def __str__(self) -> str:
                return self._message

        client = LLMClient(api_key="mock")
        assert not client._is_retryable(FakeAPIStatusError(401, "Unauthorized"))
        assert not client._is_retryable(FakeAPIStatusError(422, "Unprocessable"))
        assert client._is_retryable(FakeAPIStatusError(429, "Rate Limited"))
        assert client._is_retryable(FakeAPIStatusError(500, "Internal Server Error"))
        assert client._is_retryable(FakeAPIStatusError(503, "Service Unavailable"))
