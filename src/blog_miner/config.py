"""配置管理。"""

from __future__ import annotations

import os
from pathlib import Path


class Config:
    """项目配置。优先环境变量，其次默认值。"""

    def __init__(self) -> None:
        self.claude_home = Path(os.environ.get("CLAUDE_HOME", Path.home() / ".claude"))
        self.kimi_home = Path(os.environ.get("KIMI_CODE_HOME", Path.home() / ".kimi-code"))
        self.data_dir = Path(os.environ.get("BLOG_MINER_DATA", "data"))
        self.db_path = Path(os.environ.get("BLOG_MINER_DB", self.data_dir / "blog_miner.sqlite"))
        self.terms_path = Path(os.environ.get("BLOG_MINER_TERMS", "config/proprietary_terms.txt"))
        self.default_days = int(os.environ.get("BLOG_MINER_DAYS", "7"))

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)


# 全局默认配置实例
CONFIG = Config()
