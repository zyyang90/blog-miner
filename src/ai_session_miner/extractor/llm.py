"""OpenAI 兼容 LLM 客户端封装。"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from ..config import CONFIG


class LLMError(Exception):
    """LLM 调用失败。"""

    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


def _try_parse_json(text: str) -> dict[str, Any] | None:
    """从 LLM 输出中解析 JSON，支持被 markdown 代码块包裹的情况。"""
    text = text.strip()
    if not text:
        return None

    # 尝试直接解析
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # 尝试从 ```json ... ``` 代码块中提取
    block_match = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL | re.IGNORECASE)
    if block_match:
        try:
            return json.loads(block_match.group(1))
        except json.JSONDecodeError:
            pass

    # 尝试从第一个 { 到最后一个 } 提取
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            pass

    return None


class LLMClient:
    """OpenAI 兼容 LLM 客户端。"""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        max_tokens: int | None = None,
        timeout: int | None = None,
    ) -> None:
        self.base_url = base_url or CONFIG.llm_base_url
        self.api_key = api_key or CONFIG.llm_api_key
        self.model = model or CONFIG.llm_model
        self.max_tokens = max_tokens or CONFIG.llm_max_tokens
        self.timeout = timeout or CONFIG.llm_timeout
        self._client: Any | None = None

    def _ensure_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from openai import OpenAI
        except ImportError as e:
            raise LLMError("openai package not installed") from e

        if not self.api_key:
            raise LLMError(
                "LLM_API_KEY not set. "
                "Set it via environment variable, e.g. LLM_API_KEY=your-key. "
                "For local Ollama, use any non-empty string like LLM_API_KEY=ollama."
            )

        self._client = OpenAI(
            base_url=self.base_url,
            api_key=self.api_key,
            timeout=self.timeout,
        )
        return self._client

    def complete(
        self,
        prompt: str,
        max_retries: int = 3,
        temperature: float = 0.3,
    ) -> dict[str, Any]:
        """调用 LLM，返回解析后的 JSON dict。"""
        client = self._ensure_client()
        last_error: Exception | None = None

        start_time = time.time()
        for attempt in range(max_retries):
            try:
                response = client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": "You are a helpful technical editor."},
                        {"role": "user", "content": prompt},
                    ],
                    max_tokens=self.max_tokens,
                    temperature=temperature,
                )
                raw_text = response.choices[0].message.content or ""
                parsed = _try_parse_json(raw_text)
                if parsed is None:
                    raise LLMError(f"Failed to parse JSON from LLM output: {raw_text[:200]}")
                return parsed
            except Exception as e:
                last_error = e
                if not self._is_retryable(e):
                    break
                if attempt < max_retries - 1:
                    time.sleep(2 ** attempt)
                continue

        elapsed = time.time() - start_time
        raise LLMError(
            f"LLM call failed after {attempt + 1} attempt(s) ({elapsed:.1f}s): {last_error}",
            retryable=self._is_retryable(last_error) if last_error else False,
        )

    def _is_retryable(self, error: Exception) -> bool:
        """判断错误是否值得重试。4xx / 鉴权类错误直接短路。"""
        try:
            from openai import APIStatusError

            if isinstance(error, APIStatusError):
                status = getattr(error, "status_code", None)
                if status is not None:
                    # 4xx 客户端错误不重试（401 坏 key、403 无权限、422 参数错等）
                    return status >= 500 or status in (408, 429)
        except ImportError:
            pass

        # 网络层错误通常可重试；其他保守认为可重试
        error_msg = str(error).lower()
        non_retryable = (
            "authentication",
            "unauthorized",
            "invalid api key",
            "not authorized",
            "api key",
            "llm_api_key not set",
        )
        if any(kw in error_msg for kw in non_retryable):
            return False
        return True
