"""规则初筛：无 LLM，基于信号打分。"""

from __future__ import annotations

import re

from pydantic import BaseModel

from ..models import Session


class PrefilterResult(BaseModel):
    """初筛结果。"""

    score: float  # 0–100
    reasons: list[str]  # 命中信号说明
    is_candidate: bool  # 是否达到候选阈值


# 信号权重（可配）
_WEIGHTS = {
    "short_session_penalty": -30.0,  # turn 数 < 4
    "reasonable_length": 15.0,  # 总文本长度在合理区间
    "has_code": 25.0,  # 含代码块 / diff
    "has_error": 20.0,  # 含报错关键词
    "has_resolution": 20.0,  # 含解决信号
    "trivial_command_penalty": -25.0,  # 纯命令/浏览
}

# 合理长度区间（字符数）
_MIN_REASONABLE_LENGTH = 200
_MAX_REASONABLE_LENGTH = 20000

# 正则信号
_CODE_PATTERNS = [
    re.compile(r"```"),
    re.compile(r"diff --git"),
    re.compile(r"@@ -\d+,\d+ "),
    re.compile(r"\b(def |class |function |const |let |var |import |export )", re.IGNORECASE),
    re.compile(r"[a-zA-Z0-9_/\-]+\.(py|js|ts|go|rs|java|cpp|c|h|md|yaml|yml|json|toml)\b"),
]

_ERROR_PATTERNS = [
    re.compile(r"\b(Error|Exception|Traceback|panic|failed|failure|timed out|timeout)\b", re.IGNORECASE),
    re.compile(r"\b(报错|错误|失败|异常|超时)\b"),
]

_RESOLUTION_PATTERNS = [
    re.compile(r"\b(fixed|works? now|resolved|pass(es|ed)?|green|通过|解决|完成)\b", re.IGNORECASE),
]

_TRIVIAL_PATTERNS = [
    re.compile(r"^(\s*/[a-zA-Z]+\s+)+$"),  # 纯命令
]


def _join_text(session: Session) -> str:
    return "\n\n".join(turn.text for turn in session.turns)


def score_session(session: Session, min_score: float = 30.0) -> PrefilterResult:
    """基于廉价规则对会话打分。"""
    reasons: list[str] = []
    score = 0.0

    full_text = _join_text(session)
    text_length = len(full_text)
    turn_count = len(session.turns)

    # 1. turn 数惩罚
    if turn_count < 4:
        score += _WEIGHTS["short_session_penalty"]
        reasons.append(f"turn_count={turn_count} < 4")

    # 2. 总长度加分/惩罚
    if _MIN_REASONABLE_LENGTH <= text_length <= _MAX_REASONABLE_LENGTH:
        score += _WEIGHTS["reasonable_length"]
        reasons.append(f"length={text_length} in reasonable range")

    # 3. 代码 / diff 信号
    has_code = any(p.search(full_text) for p in _CODE_PATTERNS)
    if has_code:
        score += _WEIGHTS["has_code"]
        reasons.append("contains code/diff/file references")

    # 4. 报错信号
    has_error = any(p.search(full_text) for p in _ERROR_PATTERNS)
    if has_error:
        score += _WEIGHTS["has_error"]
        reasons.append("contains error keywords")

    # 5. 解决信号
    has_resolution = any(p.search(full_text) for p in _RESOLUTION_PATTERNS)
    if has_resolution:
        score += _WEIGHTS["has_resolution"]
        reasons.append("contains resolution keywords")

    # 6. 纯命令/琐碎惩罚
    is_trivial = all(p.match(full_text) for p in _TRIVIAL_PATTERNS) if _TRIVIAL_PATTERNS else False
    # 更实用的判定：会话很短且无代码/报错/解决
    if turn_count <= 2 and not has_code and not has_error and not has_resolution:
        is_trivial = True
    if is_trivial:
        score += _WEIGHTS["trivial_command_penalty"]
        reasons.append("trivial/short exchange")

    # 裁剪到 0–100
    score = max(0.0, min(100.0, score))

    return PrefilterResult(
        score=score,
        reasons=reasons,
        is_candidate=score >= min_score,
    )
