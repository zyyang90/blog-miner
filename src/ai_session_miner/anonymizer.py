"""脱敏模块：正则 + 专有词典 + 反向校验。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


class SensitiveDataLeak(Exception):
    """反向校验发现残留敏感数据时抛出。"""

    def __init__(self, message: str, hits: list[str]) -> None:
        super().__init__(message)
        self.hits = hits


# ---------------------------------------------------------------------------
# 第一层：正则规则
# ---------------------------------------------------------------------------
_REGEX_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # API key（OpenAI / Anthropic 风格）
    (re.compile(r"\b(sk-[a-zA-Z0-9_-]{20,})\b", re.IGNORECASE), "<API_KEY>"),
    # 邮箱地址
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "<EMAIL>"),
    # IPv4 地址
    (
        re.compile(
            r"\b(?:25[0-5]|2[0-4]\d|1\d{2}|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d{2}|[1-9]?\d)){3}\b"
        ),
        "<IP>",
    ),
    # 公司 / 内网域名
    # 注意：internal/corp/local/lan/private/svc/cluster/k8s 等后缀前必须至少有一个域名段，
    # 避免误伤 "local-command-caveat" 中的裸词 "local"。
    (
        re.compile(
            r"\b(?:[a-zA-Z0-9_-]+\.)+(?:taosdata\.com|tdengine\.com|internal|corp|local|lan|private|svc|cluster|k8s)\b",
            re.IGNORECASE,
        ),
        "<INTERNAL_DOMAIN>",
    ),
    # 公司主域名本身（无前缀的情况）
    (
        re.compile(r"\b(?:taosdata\.com|tdengine\.com)\b", re.IGNORECASE),
        "<INTERNAL_DOMAIN>",
    ),
    # 密码 / secret 赋值
    (
        re.compile(r"(password|passwd|pwd|secret)\s*[:=]\s*[^\s\"']+", re.IGNORECASE),
        r"\1=<SECRET>",
    ),
]

# 键名命中即脱敏的敏感字段
_REDACTED_VALUE_KEYS = frozenset({
    "api_key",
    "token",
    "secret",
    "password",
    "passwd",
    "pwd",
    "access_token",
    "refresh_token",
    "signature",
    "authorization",
    "client_secret",
})

# ---------------------------------------------------------------------------
# 第二层：专有词词典（运行时加载）
# ---------------------------------------------------------------------------


class ProprietaryTerms:
    """专有词词典。"""

    def __init__(self, terms: list[str] | None = None) -> None:
        self.terms: list[str] = []
        self._patterns: list[tuple[re.Pattern[str], str]] = []
        if terms:
            self.update(terms)

    @classmethod
    def from_file(cls, path: Path) -> "ProprietaryTerms":
        if not path.exists():
            return cls([])
        terms: list[str] = []
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    terms.append(line)
        return cls(terms)

    def update(self, terms: list[str]) -> None:
        """更新词典并重新编译正则。"""
        # 去重，按长度降序，避免短词先匹配导致长词残留
        unique = sorted(set(t.strip() for t in terms if t.strip()), key=len, reverse=True)
        self.terms = unique
        self._patterns = []
        for term in unique:
            # 转义特殊字符，子串匹配，大小写不敏感
            # 专有词常以子串形式出现在标识符中（如 pi_taosx、taosx-opc），
            # 因此不用 \b 整词边界。
            escaped = re.escape(term)
            pattern = re.compile(escaped, re.IGNORECASE)
            self._patterns.append((pattern, "<TERM>"))

    def desensitize_text(self, text: str) -> str:
        for pattern, replacement in self._patterns:
            text = pattern.sub(replacement, text)
        return text


# 全局默认实例，可被调用方替换
DEFAULT_TERMS = ProprietaryTerms()


# ---------------------------------------------------------------------------
# 第三层：反向校验
# ---------------------------------------------------------------------------
_RESIDUE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # 公司邮箱/域名
    (re.compile(r"\b[A-Za-z0-9._%+-]+@(?:taosdata|tdengine)\.com\b", re.IGNORECASE), "company email"),
    (re.compile(r"\b(?:taosdata\.com|tdengine\.com)\b", re.IGNORECASE), "company domain"),
    # 任意邮箱 / password 赋值（兜底，防止正向正则改坏后漏网）
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "email"),
    # 匹配 password=xxx / secret=xxx，但排除已替换的占位符（如 <SECRET>、<REDACTED>）
    (
        re.compile(
            r"(password|passwd|pwd|secret)\s*[:=]\s*(?!<SECRET>|<REDACTED>)[^\s\"']+",
            re.IGNORECASE,
        ),
        "password/secret",
    ),
    # API key（与正向规则阈值保持一致：sk- 后至少 20 位，避免误伤 sk-notification 等）
    (re.compile(r"\b(sk-[a-zA-Z0-9_-]{20,})\b", re.IGNORECASE), "api key"),
    (
        re.compile(
            r"\b(?:25[0-5]|2[0-4]\d|1\d{2}|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d{2}|[1-9]?\d)){3}\b"
        ),
        "ip",
    ),
]


def _collect_text(value: Any) -> str:
    """把任意 JSON 值展平为文本，用于反向校验。"""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return " ".join(_collect_text(v) for v in value.values())
    if isinstance(value, list):
        return " ".join(_collect_text(v) for v in value)
    return str(value)


def assert_clean(value: Any, terms: ProprietaryTerms | None = None) -> None:
    """反向校验：若发现残留敏感模式，抛出 SensitiveDataLeak。"""
    text = _collect_text(value)
    hits: list[str] = []

    for pattern, name in _RESIDUE_PATTERNS:
        for match in pattern.finditer(text):
            hits.append(f"{name}: {match.group()}")

    terms = terms or DEFAULT_TERMS
    for term in terms.terms:
        escaped = re.escape(term)
        pattern = re.compile(escaped, re.IGNORECASE)
        for match in pattern.finditer(text):
            hits.append(f"proprietary term '{term}': {match.group()}")

    if hits:
        raise SensitiveDataLeak(f"脱敏自检失败，发现 {len(hits)} 处残留", hits)


# ---------------------------------------------------------------------------
# 值级脱敏
# ---------------------------------------------------------------------------
def is_image_block(value: Any) -> bool:
    """判断是否为 base64 图片块。"""
    if not isinstance(value, dict):
        return False
    if value.get("type") != "image":
        return False
    source = value.get("source")
    if isinstance(source, dict) and source.get("type") == "base64":
        return True
    if isinstance(source, dict):
        data = source.get("data", "")
        url = source.get("url", "")
        if isinstance(data, str) and data.startswith("data:image"):
            return True
        if isinstance(url, str) and url.startswith("data:image"):
            return True
    return False


def desensitize_text(text: str, terms: ProprietaryTerms | None = None) -> str:
    """对纯文本进行正则 + 词典脱敏。"""
    for pattern, replacement in _REGEX_PATTERNS:
        text = pattern.sub(replacement, text)
    terms = terms or DEFAULT_TERMS
    text = terms.desensitize_text(text)
    return text


def desensitize_value(value: Any, terms: ProprietaryTerms | None = None) -> Any:
    """递归脱敏 JSON 可序列化对象。"""
    if is_image_block(value):
        return {"type": "image", "source": "<IMAGE>"}
    if isinstance(value, str):
        return desensitize_text(value, terms)
    if isinstance(value, dict):
        return {
            k: "<REDACTED>" if k.lower() in _REDACTED_VALUE_KEYS else desensitize_value(v, terms)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [desensitize_value(v, terms) for v in value]
    return value
