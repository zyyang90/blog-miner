"""统一数据模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

Role = Literal["user", "assistant", "system", "tool"]
Tool = Literal["claude", "kimi"]


class Turn(BaseModel):
    """单条归一化会话记录。"""

    role: Role
    text: str = ""  # 脱敏后的纯文本视图，供 LLM 阅读
    raw: dict[str, Any] = Field(default_factory=dict)  # 原始记录全量保留（已脱敏）
    timestamp: datetime | None = None
    parent_uuid: str | None = None
    tokens: int | None = None


class Session(BaseModel):
    """一个完整的 agent 会话。"""

    session_id: str
    tool: Tool
    project: str
    created_at: datetime
    turns: list[Turn]
    source_path: str
    snapshot_at: datetime
    # 非对话事件（已脱敏）。主要用于 Kimi 的 context.append_loop_event
    # （tool.call / tool.result 等工具调用序列）与 apply_compaction：
    # 它们不进对话主链，但是技能挖掘（见 README 第 11 节）的核心原料，
    # 必须在采集阶段固化进快照，不能依赖事后重读已可能被 compact 的源文件。
    # Claude 的工具调用已在 turn.raw 中，此字段通常为空。
    events: list[dict[str, Any]] = Field(default_factory=list)

    def content_hash(self) -> str:
        """基于会话核心内容生成指纹，用于去重和变化检测。

        设计取舍：
        - 只取首尾 turn 文本 + turn 数量 + 事件数量 + 创建时间，计算便宜。
        - 能可靠检测"会话变长"或"尾部被 compact"这类常见变化。
        - 局限：若中段被 compact 而首尾和条数不变，不会触发新快照。
          对 MVP 可接受；若需要精确 diff，可在后续阶段引入全内容 hash。
        """
        from hashlib import sha256

        first_text = self.turns[0].text if self.turns else ""
        last_text = self.turns[-1].text if self.turns else ""
        payload = (
            f"{self.session_id}|{len(self.turns)}|{len(self.events)}"
            f"|{first_text}|{last_text}|{self.created_at.isoformat()}"
        )
        return sha256(payload.encode("utf-8")).hexdigest()


class ExtractedNote(BaseModel):
    """单会话萃取出的结构化笔记。"""

    session_id: str
    tool: Tool
    project: str
    content_hash: str  # 来源快照的指纹，用于增量缓存
    topic: str  # 主题（一句话）
    problem: str  # 解决的问题
    key_insights: str  # 关键思路
    key_code: str  # 关键代码 / 命令（可为空）
    pitfalls: str  # 踩坑点（可为空）
    blog_worthiness: int  # 博客价值 1–5
    tags: list[str] = Field(default_factory=list)  # 主题标签
    model: str  # 产出该笔记的模型标识
    prefilter_score: float  # 初筛得分
    extracted_at: datetime
