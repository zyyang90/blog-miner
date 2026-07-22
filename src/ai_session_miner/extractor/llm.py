"""LLM 客户端：支持 OpenAI 兼容接口与 Claude Code headless 双后端。

后端通过 LLM_BACKEND 选择（auto / openai / claude-code）：
- openai：调用 OpenAI 兼容接口（需 LLM_API_KEY）。
- claude-code：调用本机 `claude -p` headless 模式，复用 Claude 订阅，无需 key。
- auto（默认）：有 LLM_API_KEY 用 openai，否则有 claude CLI 用 claude-code。

两个对外方法：
- complete()      返回解析后的 JSON dict（知识萃取用，签名保持稳定）。
- complete_text() 返回模型原始文本（博客成文等非 JSON 场景用）。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from typing import Any, Protocol

from ..config import CONFIG


class LLMError(Exception):
    """LLM 调用失败。"""

    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


# 萃取场景的默认 system 提示
_EDITOR_SYSTEM = "You are a helpful technical editor."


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


def _is_retryable_error(error: Exception) -> bool:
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


class LLMBackend(Protocol):
    """LLM 后端协议：给定 prompt 与 system，返回模型的原始文本输出。"""

    def invoke(self, prompt: str, system: str, temperature: float) -> str: ...


class OpenAIBackend:
    """OpenAI 兼容接口后端。"""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        max_tokens: int,
        timeout: int,
    ) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens
        self.timeout = timeout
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
                "For local Ollama, use any non-empty string like LLM_API_KEY=ollama. "
                "Or set LLM_BACKEND=claude-code to reuse the local Claude CLI."
            )

        self._client = OpenAI(
            base_url=self.base_url,
            api_key=self.api_key,
            timeout=self.timeout,
        )
        return self._client

    def invoke(self, prompt: str, system: str, temperature: float) -> str:
        client = self._ensure_client()
        response = client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            max_tokens=self.max_tokens,
            temperature=temperature,
        )
        return response.choices[0].message.content or ""


class ClaudeCodeBackend:
    """Claude Code headless 后端：通过 `claude -p` 子进程调用，复用本机订阅。

    - 从 stdin 喂 prompt（避免超长 / 转义 / shell 注入问题）。
    - --output-format text 取纯文本输出。
    - --allowedTools "" 禁用所有工具，确保只产出文本、无副作用。
    """

    def __init__(
        self,
        binary: str | None = None,
        model: str | None = None,
        timeout: int | None = None,
    ) -> None:
        self.binary = binary or CONFIG.claude_binary
        # 实际传给 --model 的值；None 表示用 claude 默认模型
        self._explicit_model = model
        # 标识：供 note.model 记录；未指定时记为 claude-code
        self.model = model or "claude-code"
        self.timeout = timeout or CONFIG.llm_timeout
        if not _claude_available(self.binary):
            raise LLMError(
                f"claude CLI not found at '{self.binary}'. "
                "Install Claude Code CLI or set CLAUDE_BINARY."
            )

    def invoke(self, prompt: str, system: str, temperature: float) -> str:
        # Claude CLI 没有显式 system role，把 system 前置拼到 prompt
        full = f"{system}\n\n{prompt}" if system else prompt
        cmd = [self.binary, "-p", "--output-format", "text", "--allowedTools", ""]
        if self._explicit_model:
            cmd += ["--model", self._explicit_model]
        try:
            proc = subprocess.run(
                cmd,
                input=full,
                capture_output=True,
                text=True,
                timeout=self.timeout,
            )
        except subprocess.TimeoutExpired as e:
            raise LLMError(
                f"claude -p timed out after {self.timeout}s", retryable=True
            ) from e
        if proc.returncode != 0:
            raise LLMError(
                f"claude -p failed (rc={proc.returncode}): {proc.stderr.strip()[:300]}",
                retryable=True,
            )
        return proc.stdout.strip()


def _claude_available(binary: str | None = None) -> bool:
    return shutil.which(binary or CONFIG.claude_binary) is not None


def select_backend(
    backend: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    max_tokens: int | None = None,
    timeout: int | None = None,
) -> LLMBackend:
    """按配置 / 显式参数选择后端。

    - 显式 claude-code → ClaudeCodeBackend（不可用即报错）。
    - 显式 openai → OpenAIBackend。
    - auto：有 key 用 openai；否则有 claude CLI 用 claude-code；都没有则回退 openai
      （不在构造期报错，把 key 缺失延迟到 invoke 时抛，便于测试 / CI）。
    """
    choice = (backend or CONFIG.llm_backend).lower()
    eff_key = api_key if api_key is not None else CONFIG.llm_api_key

    if choice == "claude-code":
        return ClaudeCodeBackend(model=model, timeout=timeout)
    if choice == "openai":
        return OpenAIBackend(
            base_url or CONFIG.llm_base_url,
            eff_key,
            model or CONFIG.llm_model,
            max_tokens or CONFIG.llm_max_tokens,
            timeout or CONFIG.llm_timeout,
        )
    # auto
    if eff_key:
        return OpenAIBackend(
            base_url or CONFIG.llm_base_url,
            eff_key,
            model or CONFIG.llm_model,
            max_tokens or CONFIG.llm_max_tokens,
            timeout or CONFIG.llm_timeout,
        )
    if _claude_available():
        return ClaudeCodeBackend(model=model, timeout=timeout)
    # auto 但既无 key 也无 claude：回退 openai，invoke 时会报 key 未设
    return OpenAIBackend(
        base_url or CONFIG.llm_base_url,
        eff_key,
        model or CONFIG.llm_model,
        max_tokens or CONFIG.llm_max_tokens,
        timeout or CONFIG.llm_timeout,
    )


class LLMClient:
    """LLM 客户端。

    complete()      → dict（萃取用，签名保持稳定，不破坏既有调用与测试）。
    complete_text() → str （成文用，返回原始文本不解析）。
    """

    def __init__(
        self,
        backend: LLMBackend | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        max_tokens: int | None = None,
        timeout: int | None = None,
    ) -> None:
        if backend is not None:
            self.backend = backend
        else:
            self.backend = select_backend(
                base_url=base_url,
                api_key=api_key,
                model=model,
                max_tokens=max_tokens,
                timeout=timeout,
            )
        self.model = getattr(self.backend, "model", model or CONFIG.llm_model)

    def _invoke_with_retry(
        self,
        prompt: str,
        system: str,
        max_retries: int,
        temperature: float,
    ) -> str:
        last_error: Exception | None = None
        for attempt in range(max_retries):
            try:
                return self.backend.invoke(prompt, system, temperature)
            except Exception as e:
                last_error = e
                if not _is_retryable_error(e):
                    break
                if attempt < max_retries - 1:
                    time.sleep(2 ** attempt)
                continue

        raise LLMError(
            f"LLM call failed after {max_retries} attempt(s): {last_error}",
            retryable=_is_retryable_error(last_error) if last_error else False,
        )

    def complete(
        self,
        prompt: str,
        max_retries: int = 3,
        temperature: float = 0.3,
    ) -> dict[str, Any]:
        """调用 LLM，返回解析后的 JSON dict。"""
        text = self._invoke_with_retry(prompt, _EDITOR_SYSTEM, max_retries, temperature)
        parsed = _try_parse_json(text)
        if parsed is None:
            raise LLMError(f"Failed to parse JSON from LLM output: {text[:200]}")
        return parsed

    def complete_text(
        self,
        prompt: str,
        system: str = "",
        max_retries: int = 3,
        temperature: float = 0.5,
    ) -> str:
        """调用 LLM，返回原始文本（用于成文等非 JSON 场景）。"""
        return self._invoke_with_retry(prompt, system, max_retries, temperature)

    def _is_retryable(self, error: Exception) -> bool:
        """向后兼容：旧测试直接调用 client._is_retryable(...)。"""
        return _is_retryable_error(error)
