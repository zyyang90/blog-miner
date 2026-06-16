"""提示词模板。"""

from __future__ import annotations


EXTRACTION_PROMPT = """你是一名技术编辑。下面是一段已经过脱敏处理的 agent 会话记录。
请判断它是否值得写成一篇技术博客，并萃取核心要点。

要求：
1. 严格输出 JSON，不要包含任何额外文字。
2. JSON 字段如下：
{
  "topic": "一句话主题",
  "problem": "解决的问题或场景",
  "key_insights": "关键思路、方案和原理",
  "key_code": "关键代码、命令或配置，没有则空字符串",
  "pitfalls": "踩坑点、注意事项，没有则空字符串",
  "blog_worthiness": 1-5 的整数（5=非常值得写，1=琐碎不值得）,
  "tags": ["标签1", "标签2", "..."]
}
3. blog_worthiness 评分标准：
   - 5：解决了有普遍性的技术难题，有完整方案和代码，极具分享价值
   - 4：有明确技术点和解决方案，适合写成博客
   - 3：有一定技术内容，但可能偏流程或偏项目内部
   - 2：技术内容单薄，或者过于项目特定
   - 1：闲聊、纯命令操作、无结论

会话内容：
<<SESSION_TEXT>>
"""


MAP_PROMPT = """你是一名技术编辑。下面是一段较长 agent 会话的局部片段（已脱敏）。
请只提取该片段中的关键事实和要点，用简洁的条目列出，供后续汇总成完整笔记。
不要输出 JSON，只输出要点列表。

片段内容：
<<CHUNK_TEXT>>
"""


REDUCE_PROMPT = """你是一名技术编辑。下面是多个局部片段要点的汇总（已脱敏）。
请基于这些要点，判断整体是否值得写成技术博客，并输出最终结构化笔记。

要求：
1. 严格输出 JSON，不要包含任何额外文字。
2. JSON 字段如下：
{
  "topic": "一句话主题",
  "problem": "解决的问题或场景",
  "key_insights": "关键思路、方案和原理",
  "key_code": "关键代码、命令或配置，没有则空字符串",
  "pitfalls": "踩坑点、注意事项，没有则空字符串",
  "blog_worthiness": 1-5 的整数（5=非常值得写，1=琐碎不值得）,
  "tags": ["标签1", "标签2", "..."]
}

局部要点：
<<CHUNK_SUMMARIES>>
"""


def render_extraction_prompt(session_text: str) -> str:
    return EXTRACTION_PROMPT.replace("<<SESSION_TEXT>>", session_text)


def render_map_prompt(chunk_text: str) -> str:
    return MAP_PROMPT.replace("<<CHUNK_TEXT>>", chunk_text)


def render_reduce_prompt(chunk_summaries: str) -> str:
    return REDUCE_PROMPT.replace("<<CHUNK_SUMMARIES>>", chunk_summaries)
