"""成文测试（mock LLM，不联网）。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from ai_session_miner.anonymizer import ProprietaryTerms, SensitiveDataLeak
from ai_session_miner.composer.candidates import BlogCandidate
from ai_session_miner.composer.compose import compose_candidate
from ai_session_miner.extractor.llm import LLMClient
from ai_session_miner.models import ExtractedNote, Session, Turn
from ai_session_miner.storage import Storage


def _note(session_id: str = "s1", topic: str = "测试主题", worthiness: int = 4) -> ExtractedNote:
    return ExtractedNote(
        session_id=session_id,
        tool="claude",
        project="/x",
        content_hash="h",
        topic=topic,
        problem="解决了 X 问题",
        key_insights="思路是 Y",
        key_code="echo hi",
        pitfalls="踩坑 Z",
        blog_worthiness=worthiness,
        tags=["t"],
        model="m",
        prefilter_score=10.0,
        extracted_at=datetime(2026, 7, 1, tzinfo=timezone.utc),
    )


class TextMockLLM(LLMClient):
    """重写 complete_text 返回固定正文；可选记录传入 prompt。"""

    def __init__(self, text: str = "## 前言\n动机\n\n## 总结\n收获", seen: list[str] | None = None) -> None:
        self.text = text
        self.seen = seen
        self.model = "mock"
        self.backend = None  # type: ignore[assignment]

    def complete_text(self, prompt: str, system: str = "", max_retries: int = 3, temperature: float = 0.5) -> str:
        if self.seen is not None:
            self.seen.append(prompt)
        return self.text


@pytest.fixture
def tmp_storage(tmp_path: Path) -> Storage:
    return Storage(tmp_path / "t.sqlite")


def test_compose_writes_draft(tmp_storage: Storage, tmp_path: Path) -> None:
    cand = BlogCandidate(note=_note(), score=4)
    llm = TextMockLLM(text="## 前言\n动机\n\n## 总结\n收获")
    out_dir = tmp_path / "drafts"

    path = compose_candidate(cand, tmp_storage, llm, ProprietaryTerms([]), out_dir)

    assert path.exists()
    content = path.read_text(encoding="utf-8")
    assert "测试主题" in content
    assert "## 前言" in content
    assert "来源" in content  # 来源脚注
    assert "claude" in content
    assert "待人工润色" in content


def test_compose_only_uses_turn_text_not_raw(tmp_storage: Storage, tmp_path: Path) -> None:
    session = Session(
        session_id="s1",
        tool="claude",
        project="/x",
        created_at=datetime(2026, 7, 1, tzinfo=timezone.utc),
        turns=[Turn(role="user", text="干净的正文片段", raw={"secret": "TOPSECRET_XYZ"})],
        source_path="/x.jsonl",
        snapshot_at=datetime(2026, 7, 1, tzinfo=timezone.utc),
    )
    tmp_storage.save(session)

    seen: list[str] = []
    llm = TextMockLLM(text="正文", seen=seen)
    cand = BlogCandidate(note=_note(), score=4)

    compose_candidate(cand, tmp_storage, llm, ProprietaryTerms([]), tmp_path / "d", with_session=True)

    assert seen, "LLM 应被调用"
    prompt = seen[0]
    assert "干净的正文片段" in prompt
    assert "TOPSECRET_XYZ" not in prompt  # raw 不外泄


def test_compose_blocked_by_sensitive_material(tmp_storage: Storage, tmp_path: Path) -> None:
    cand = BlogCandidate(note=_note(topic="联系 zyyang@taosdata.com 的问题"), score=4)
    llm = TextMockLLM()
    terms = ProprietaryTerms(["taosx"])
    out_dir = tmp_path / "drafts"

    with pytest.raises(SensitiveDataLeak):
        compose_candidate(cand, tmp_storage, llm, terms, out_dir)

    assert not list(out_dir.glob("*.md")) if out_dir.exists() else True


def test_select_by_note_noninteractive(tmp_path: Path) -> None:
    from ai_session_miner.composer.select import select_by_note
    from ai_session_miner.composer.candidates import BlogCandidate

    cands = [
        BlogCandidate(note=_note("aaa"), score=4),
        BlogCandidate(note=_note("bbb"), score=4),
    ]
    assert select_by_note(cands, "bbb") is cands[1]
    assert select_by_note(cands, "nope") is None


def test_select_interactive_safe_exit_non_tty() -> None:
    from ai_session_miner.composer.candidates import BlogCandidate
    from ai_session_miner.composer.select import select_interactive

    cands = [BlogCandidate(note=_note("s1"), score=4)]
    out: list[str] = []
    # interactive=False 模拟非 TTY，应安全返回 None 不读输入
    result = select_interactive(cands, out=out.append, interactive=False)
    assert result is None
    assert any("非交互" in o for o in out)


def test_select_interactive_picks_index() -> None:
    from ai_session_miner.composer.candidates import BlogCandidate
    from ai_session_miner.composer.select import select_interactive

    cands = [
        BlogCandidate(note=_note("s1"), score=5),
        BlogCandidate(note=_note("s2"), score=4),
    ]
    picked = select_interactive(cands, input_fn=lambda _: "2", interactive=True)
    assert picked is cands[1]


def test_compose_sanitizes_llm_output(tmp_storage: Storage, tmp_path: Path) -> None:
    """LLM 成文时即使脑补出专有词，正文也必须在落盘前被脱敏。"""
    cand = BlogCandidate(note=_note(topic="普通主题"), score=4)
    llm = TextMockLLM(text="## 前言\n用 TDengine 时遇到的坑\n\n## 总结\n收")
    terms = ProprietaryTerms(["tdengine"])

    path = compose_candidate(cand, tmp_storage, llm, terms, tmp_path / "d")

    content = path.read_text(encoding="utf-8")
    assert "TDengine" not in content
    assert "<TERM>" in content
