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


class _FakeBackend:
    model = "fake-model"

    def invoke(self, prompt: str, system: str, temperature: float) -> str:
        return "raw markdown"


class TestBackendSelection:
    def test_explicit_openai(self) -> None:
        from ai_session_miner.extractor.llm import OpenAIBackend, select_backend

        backend = select_backend(backend="openai", api_key="x")
        assert isinstance(backend, OpenAIBackend)

    def test_auto_prefers_openai_when_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from ai_session_miner.extractor import llm as llm_mod
        from ai_session_miner.extractor.llm import OpenAIBackend, select_backend

        monkeypatch.setattr(llm_mod.CONFIG, "llm_backend", "auto")
        monkeypatch.setattr(llm_mod.CONFIG, "llm_api_key", "sk-test")
        backend = select_backend()
        assert isinstance(backend, OpenAIBackend)

    def test_explicit_claude_uses_claude_when_available(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from ai_session_miner.extractor import llm as llm_mod
        from ai_session_miner.extractor.llm import ClaudeCodeBackend, select_backend

        monkeypatch.setattr(llm_mod, "_claude_available", lambda binary=None: True)
        backend = select_backend(backend="claude-code")
        assert isinstance(backend, ClaudeCodeBackend)


class TestCompleteTextAndJson:
    def test_complete_text_returns_raw(self) -> None:
        from ai_session_miner.extractor.llm import LLMClient

        client = LLMClient(backend=_FakeBackend())
        assert client.complete_text("hi") == "raw markdown"
        assert client.model == "fake-model"

    def test_complete_parses_json(self) -> None:
        from ai_session_miner.extractor.llm import LLMClient

        class JsonBackend:
            model = "fake"

            def invoke(self, prompt: str, system: str, temperature: float) -> str:
                return '{"topic": "x", "blog_worthiness": 3}'

        client = LLMClient(backend=JsonBackend())
        d = client.complete("hi")
        assert d["topic"] == "x"
