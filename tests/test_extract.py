"""Extract 编排测试（全部 mock LLM，不联网）。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from ai_session_miner.anonymizer import ProprietaryTerms
from ai_session_miner.extractor.extract import Extractor
from ai_session_miner.extractor.llm import LLMClient, LLMError
from ai_session_miner.models import Session, Turn
from ai_session_miner.storage import Storage


def _make_session(session_id: str, text: str, tool: str = "claude") -> Session:
    return Session(
        session_id=session_id,
        tool=tool,  # type: ignore[arg-type]
        project="/test",
        created_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
        turns=[
            Turn(role="user", text="help me"),
            Turn(role="assistant", text=text),
            Turn(role="user", text="thanks"),
            Turn(role="assistant", text="fixed"),
        ],
        source_path="/test.jsonl",
        snapshot_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
    )


class MockLLMClient(LLMClient):
    """可编程 mock LLM 客户端。"""

    def __init__(
        self,
        responses: list[dict[str, Any]] | None = None,
        fail_after: int | None = None,
        text_responses: list[str] | None = None,
    ) -> None:
        # 不调用父类，避免需要真实 API key
        self.base_url = "http://mock"
        self.api_key = "mock"
        self.model = "mock-model"
        self.max_tokens = 4096
        self.timeout = 30
        self.responses = list(responses) if responses else []
        self.text_responses = list(text_responses) if text_responses else []
        self.fail_after = fail_after
        self.call_count = 0
        self._client = None

    def complete(self, prompt: str, max_retries: int = 3, temperature: float = 0.3) -> dict[str, Any]:
        self.call_count += 1
        if self.fail_after is not None and self.call_count > self.fail_after:
            raise LLMError("mock failure")
        if self.responses:
            return self.responses.pop(0)
        return {
            "topic": "Test Topic",
            "problem": "Test problem",
            "key_insights": "Test insights",
            "key_code": "",
            "pitfalls": "",
            "blog_worthiness": 4,
            "tags": ["test"],
        }

    def complete_text(self, prompt: str, system: str = "", max_retries: int = 3, temperature: float = 0.5) -> str:
        self.call_count += 1
        if self.text_responses:
            return self.text_responses.pop(0)
        return "mock 要点"


@pytest.fixture
def tmp_storage(tmp_path: Path) -> Storage:
    return Storage(tmp_path / "test.sqlite")


def test_extract_produces_note(tmp_storage: Storage) -> None:
    session = _make_session("s1", "I fixed the bug by adding retries. Error was timeout.")
    mock_llm = MockLLMClient()
    extractor = Extractor(storage=tmp_storage, llm_client=mock_llm, min_score=0.0)

    note = extractor.extract_session(session)
    assert note is not None
    assert note.session_id == "s1"
    assert note.blog_worthiness == 4
    assert note.model == "mock-model"
    assert mock_llm.call_count == 1

    # 缓存命中
    note2 = extractor.extract_session(session)
    assert note2 is not None
    assert note2.content_hash == note.content_hash
    assert mock_llm.call_count == 1  # 没有额外调用


def test_extract_cache_idempotent(tmp_storage: Storage) -> None:
    session = _make_session("s2", "Refactored the parser." * 100)
    mock_llm = MockLLMClient()
    extractor = Extractor(storage=tmp_storage, llm_client=mock_llm, min_score=0.0)

    note1 = extractor.extract_session(session)
    note2 = extractor.extract_session(session)
    assert note1 is not None and note2 is not None
    assert note1.content_hash == note2.content_hash
    assert mock_llm.call_count == 1


def test_extract_force_ignores_cache(tmp_storage: Storage) -> None:
    session = _make_session("s3", "Updated config.")
    mock_llm = MockLLMClient()
    extractor = Extractor(storage=tmp_storage, llm_client=mock_llm, min_score=0.0)

    extractor.extract_session(session)
    extractor.extract_session(session, force=True)
    assert mock_llm.call_count == 2


def test_extract_content_hash_change_reextracts(tmp_storage: Storage) -> None:
    session = _make_session("s4", "First version.")
    mock_llm = MockLLMClient()
    extractor = Extractor(storage=tmp_storage, llm_client=mock_llm, min_score=0.0)

    extractor.extract_session(session)
    session.turns[-1].text = "Second version with more details."
    extractor.extract_session(session)
    assert mock_llm.call_count == 2


def test_extract_blocked_by_clean_check(tmp_storage: Storage) -> None:
    session = _make_session("s5", "Contact zyyang@taosdata.com for details.")
    mock_llm = MockLLMClient()
    terms = ProprietaryTerms(["taosx"])
    extractor = Extractor(storage=tmp_storage, llm_client=mock_llm, terms=terms, min_score=0.0)

    with pytest.raises(Exception):  # SensitiveDataLeak
        extractor.extract_session(session)
    assert mock_llm.call_count == 0


def test_extract_llm_error_raises(tmp_storage: Storage) -> None:
    session = _make_session("s6", "Some code fix.")
    failing_llm = MockLLMClient(fail_after=0)
    extractor = Extractor(storage=tmp_storage, llm_client=failing_llm, min_score=0.0)
    with pytest.raises(LLMError):
        extractor.extract_session(session)


def test_extract_dry_run_no_llm_call(tmp_storage: Storage) -> None:
    session = _make_session("s7", "Interesting bug fix with stack trace.")
    mock_llm = MockLLMClient()
    extractor = Extractor(storage=tmp_storage, llm_client=mock_llm, min_score=0.0)

    note = extractor.extract_session(session, dry_run=True)
    assert note is not None
    assert note.blog_worthiness == 0  # dry-run 占位
    assert mock_llm.call_count == 0


def test_run_batch_with_prefilter(tmp_storage: Storage) -> None:
    candidate = _make_session("c1", "Fixed Error by editing main.py. `def fix()` works now.")
    trivial = _make_session("c2", "hi")
    mock_llm = MockLLMClient()
    extractor = Extractor(storage=tmp_storage, llm_client=mock_llm)

    notes, stats = extractor.run([candidate, trivial], dry_run=False)
    assert stats.prefilter_rejected == 1
    assert stats.extracted == 1
    assert len(notes) == 1


def test_run_dry_run_counts_candidates(tmp_storage: Storage) -> None:
    candidate = _make_session("c1", "Fixed a bug.")
    mock_llm = MockLLMClient()
    extractor = Extractor(storage=tmp_storage, llm_client=mock_llm, min_score=0.0)

    notes, stats = extractor.run([candidate], dry_run=True)
    assert stats.total == 1
    assert stats.extracted == 0
    assert stats.llm_calls == 0
    assert len(notes) == 1


def test_extract_sanitizes_llm_output(tmp_storage: Storage) -> None:
    """LLM 即使从已脱敏输入脑补出专有词，存库前也必须被 _finalize_note 脱敏。"""
    session = _make_session("s8", "Some fix with code diff. Error resolved.")
    mock_llm = MockLLMClient(
        responses=[
            {
                "topic": "TDengine 查询优化",
                "problem": "TDengine 慢查询根因",
                "key_insights": "用 TDengine 索引",
                "key_code": "select * from tdengine",
                "pitfalls": "tdengine 版本限制",
                "blog_worthiness": 4,
                "tags": ["TDengine"],
            }
        ]
    )
    terms = ProprietaryTerms(["tdengine"])
    extractor = Extractor(storage=tmp_storage, llm_client=mock_llm, terms=terms, min_score=0.0)

    note = extractor.extract_session(session)
    assert note is not None
    assert "TDengine" not in note.topic
    assert "<TERM>" in note.topic
    assert all("TDengine" not in t for t in note.tags)


def test_extract_long_session_mapreduce(tmp_storage: Storage) -> None:
    """长会话走 map-reduce：map 用 complete_text（要点文本），reduce 用 complete（JSON 笔记）。

    回归：此前 map 阶段误用 complete() 强制解析 JSON，导致所有长会话必失败。
    """
    long_text = "We fixed a nasty bug in the connector by adding retry logic. " * 400  # ~6k token
    session = _make_session("long1", long_text)
    mock_llm = MockLLMClient(
        responses=[
            {
                "topic": "长会话萃取主题",
                "problem": "p",
                "key_insights": "i",
                "key_code": "",
                "pitfalls": "",
                "blog_worthiness": 4,
                "tags": ["t"],
            }
        ],
        text_responses=["片段A要点", "片段B要点", "片段C要点", "片段D要点", "片段E要点"],
    )
    extractor = Extractor(storage=tmp_storage, llm_client=mock_llm, min_score=0.0)

    note = extractor.extract_session(session)
    assert note is not None
    assert note.topic == "长会话萃取主题"
    # map 多次 + reduce 1 次 => call_count > 1，证明走了 map-reduce 而非 single-shot
    assert mock_llm.call_count >= 2
