"""Collector 抽象基类。"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path
from typing import Any

from ..models import Session


class BaseCollector(ABC):
    """采集器抽象基类。"""

    tool: str = ""

    @abstractmethod
    def discover(self, since: datetime) -> list[Path]:
        """列出最近 since 之后修改的会话源。"""

    @abstractmethod
    def parse(self, source: Path) -> Session | None:
        """把单个会话源解析为 Session；无效返回 None。"""

    def collect(self, since: datetime) -> list[Session]:
        """发现并解析所有符合条件的会话。"""
        out: list[Session] = []
        for src in self.discover(since):
            s = self.parse(src)
            if s and s.turns:
                out.append(s)
        return out


def iter_jsonl(path: Path) -> list[dict[str, Any]]:
    """安全读取 jsonl，跳过非法行。"""
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as e:
                print(f"[warn] {path}:{i} JSON decode error: {e}")
    return records
