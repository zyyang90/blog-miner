"""博客撰写提示词（对齐 README 第 12 节）。"""

from __future__ import annotations

COMPOSE_SYSTEM = "你是一名擅长把技术实践写成博客的技术作者，文风第一人称、实事求是。"

COMPOSE_PROMPT = """下面是一份从 agent 会话中萃取的结构化笔记（已脱敏）。请就这一个主题写一篇**中文技术博客**的正文（Markdown）。

素材笔记：
<<NOTE>>

<<SESSION>>

写作要求（严格遵守）：
1. **只写这一个主题**，不要拼凑多个不相关话题。
2. 结构：`## 前言`（为什么写 / 遇到的问题与动机）→ 正文（分析与解决方法，含关键代码/命令、踩坑、取舍，可用更细的小标题）→ `## 总结`（收获与仍待探索的点）→ `## 参考`（如无参考资料则省略该节）。
   - 不要写一级标题 `#`（系统会自动加文档标题）。
3. **第一人称、实事求是**：如实写哪些有效、哪些没搞懂、哪些仍待研究；可对效果作诚实评价。
4. **不要写成手册 / 功能说明 / 规章**：要写分析、讨论、见解、踩坑过程。
5. **不要编造**：只基于上面素材写，缺的不要硬补；不要从外部整段搬运内容。
6. 关键代码 / 命令用代码块给出，确保可读。

直接输出 Markdown 正文，不要任何前置说明或 ```markdown 包裹。"""


def render_compose_prompt(note_block: str, session_block: str = "") -> str:
    """组装成文 prompt。session_block 非空时附带会话正文片段。"""
    sess = (
        "为补充细节，附上该会话的脱敏正文片段（仅供参考事实，不要原样搬运大段）：\n"
        + session_block
        if session_block
        else ""
    )
    return COMPOSE_PROMPT.replace("<<NOTE>>", note_block).replace("<<SESSION>>", sess)
