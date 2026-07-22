"""配置管理。"""

from __future__ import annotations

import os
from pathlib import Path


class Config:
    """项目配置。优先环境变量，其次默认值。"""

    def __init__(self) -> None:
        self.claude_home = Path(os.environ.get("CLAUDE_HOME", Path.home() / ".claude"))
        self.kimi_home = Path(os.environ.get("KIMI_CODE_HOME", Path.home() / ".kimi-code"))
        self.data_dir = Path(os.environ.get("AI_SESSION_MINER_DATA", "data"))
        self.db_path = Path(os.environ.get("AI_SESSION_MINER_DB", self.data_dir / "ai_session_miner.sqlite"))
        self.terms_path = Path(os.environ.get("AI_SESSION_MINER_TERMS", "config/proprietary_terms.txt"))
        self.default_days = int(os.environ.get("AI_SESSION_MINER_DAYS", "7"))

        # LLM 配置（OpenAI 兼容接口）
        self.llm_base_url = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/v1")
        self.llm_api_key = os.environ.get("LLM_API_KEY", "")
        self.llm_model = os.environ.get("LLM_MODEL", "deepseek-chat")
        self.llm_max_tokens = int(os.environ.get("LLM_MAX_TOKENS", "4096"))
        self.llm_timeout = int(os.environ.get("LLM_TIMEOUT", "120"))
        # LLM 后端选择：auto（默认，有 LLM_API_KEY 用 openai，否则用本机 claude CLI）/ openai / claude-code
        self.llm_backend = os.environ.get("LLM_BACKEND", "auto")
        # Claude Code headless 后端调用的 CLI（复用本机订阅，无需 API key）
        self.claude_binary = os.environ.get("CLAUDE_BINARY", "claude")

        # 萃取配置
        self.prefilter_min_score = float(os.environ.get("PREFILTER_MIN_SCORE", "30.0"))
        self.chunk_token_budget = int(os.environ.get("CHUNK_TOKEN_BUDGET", "4000"))
        self.chunk_size = int(os.environ.get("CHUNK_SIZE", "2000"))

        # 博客成文（Phase 3）配置
        self.compose_min_score = int(os.environ.get("COMPOSE_MIN_SCORE", "3"))
        self.drafts_dir = Path(os.environ.get("AI_SESSION_MINER_DRAFTS", "drafts"))
        # 内容导向过滤：命中这些词的笔记（手册/功能介绍/规章等工作输出型）降权或排除
        self.compose_exclude_terms = [
            t.strip()
            for t in os.environ.get(
                "COMPOSE_EXCLUDE_TERMS",
                "用户手册,使用手册,功能介绍,user manual,操作手册,规章制度,规章,release note,changelog",
            ).split(",")
            if t.strip()
        ]

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)


# 全局默认配置实例
CONFIG = Config()
