"""长会话分段：token 预算感知；超大单 turn 按段落内部切分。"""

from __future__ import annotations

from pydantic import BaseModel

from ..models import Session, Turn


class Chunk(BaseModel):
    """一个文本段，保留原始 turn 引用。"""

    index: int
    turns: list[Turn]
    text: str
    estimated_tokens: int


def estimate_tokens(text: str, chars_per_token: int = 4) -> int:
    """简单 token 估算。

    策略：分别统计 CJK 字符和非 CJK 字符。
    - CJK（中文/日文/韩文）约 1.5 chars/token
    - 英文/数字/符号约 4 chars/token
    这样比统一除以 4 更能反映中文会话的真实 token 数。
    """
    import re

    cjk_pattern = re.compile(r"[\u4e00-\u9fff\u3040-\u309f\u30a0-\u30ff\uac00-\ud7af]")
    cjk_chars = len(cjk_pattern.findall(text))
    other_chars = len(text) - cjk_chars

    tokens = cjk_chars / 1.5 + other_chars / chars_per_token
    return max(1, int(tokens))


def _split_turn_text(text: str, max_tokens: int) -> list[str]:
    """把超大 turn 文本切成多段，每段不超过约 max_tokens*3 字符。

    优先在段落（双换行）边界切；单段过长时按字符硬切。
    用于避免单条超大 turn（如巨量思考 / 检索输出）产出后端无法处理的巨型 chunk
    （实测 claude -p 对 ~23k 字符的单次输入会 rc=1 失败）。
    """
    max_chars = max(1, max_tokens * 3)
    if len(text) <= max_chars:
        return [text]
    pieces: list[str] = []
    buf = ""
    for para in text.split("\n\n"):
        candidate = f"{buf}\n\n{para}" if buf else para
        if len(candidate) > max_chars and buf:
            pieces.append(buf)
            buf = para
        else:
            buf = candidate
        while len(buf) > max_chars:
            pieces.append(buf[:max_chars])
            buf = buf[max_chars:]
    if buf:
        pieces.append(buf)
    return pieces


def chunk_session(
    session: Session,
    token_budget: int,
    chunk_size: int,
) -> list[Chunk]:
    """把会话按 turn 边界切分为多个 chunk。

    - 若整段 ≤ token_budget：返回单 chunk。
    - 否则按 chunk_size 切分，保证不切单条 turn。
    - 返回的 chunk 按顺序编号。
    """
    full_text = "\n\n".join(turn.text for turn in session.turns)
    full_tokens = estimate_tokens(full_text)

    if full_tokens <= token_budget:
        return [
            Chunk(
                index=0,
                turns=session.turns,
                text=full_text,
                estimated_tokens=full_tokens,
            )
        ]

    chunks: list[Chunk] = []
    current_turns: list[Turn] = []
    current_text = ""
    current_tokens = 0
    chunk_index = 0

    for turn in session.turns:
        turn_text = turn.text
        turn_tokens = estimate_tokens(turn_text)

        # 超大单 turn（超过预算）：内部切分，避免产出后端处理不了的巨型 chunk
        if turn_tokens > token_budget:
            if current_turns:
                chunks.append(
                    Chunk(
                        index=chunk_index,
                        turns=current_turns,
                        text=current_text,
                        estimated_tokens=current_tokens,
                    )
                )
                chunk_index += 1
                current_turns = []
                current_text = ""
                current_tokens = 0
            for piece in _split_turn_text(turn_text, token_budget):
                chunks.append(
                    Chunk(
                        index=chunk_index,
                        turns=[turn],
                        text=piece,
                        estimated_tokens=estimate_tokens(piece),
                    )
                )
                chunk_index += 1
            continue

        # 如果单条 turn 就超过 chunk_size，单独成段（不切断）
        if turn_tokens > chunk_size and current_turns:
            chunks.append(
                Chunk(
                    index=chunk_index,
                    turns=current_turns,
                    text=current_text,
                    estimated_tokens=current_tokens,
                )
            )
            chunk_index += 1
            current_turns = []
            current_text = ""
            current_tokens = 0

        # 加入当前 chunk
        current_turns.append(turn)
        current_text = f"{current_text}\n\n{turn_text}".lstrip("\n")
        current_tokens += turn_tokens

        # 达到 chunk_size 就切分
        if current_tokens >= chunk_size:
            chunks.append(
                Chunk(
                    index=chunk_index,
                    turns=current_turns,
                    text=current_text,
                    estimated_tokens=current_tokens,
                )
            )
            chunk_index += 1
            current_turns = []
            current_text = ""
            current_tokens = 0

    # 收尾
    if current_turns:
        chunks.append(
            Chunk(
                index=chunk_index,
                turns=current_turns,
                text=current_text,
                estimated_tokens=current_tokens,
            )
        )

    return chunks


def summarize_chunks(chunks: list[Chunk]) -> str:
    """把多个 chunk 的文本拼接成 map-reduce 的 reduce 输入。"""
    parts = [f"=== 片段 {c.index + 1}/{len(chunks)} ===\n{c.text}" for c in chunks]
    return "\n\n".join(parts)
