"""萃取编排：Session -> ExtractedNote。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from ..anonymizer import ProprietaryTerms, SensitiveDataLeak, assert_clean, desensitize_text
from ..config import CONFIG
from ..models import ExtractedNote, Session
from ..storage import Storage
from .chunker import chunk_session
from .llm import LLMClient, LLMError
from .prefilter import PrefilterResult, score_session
from .prompts import render_extraction_prompt, render_map_prompt, render_reduce_prompt


class ExtractStats:
    """萃取统计。"""

    def __init__(self) -> None:
        self.total = 0
        self.prefilter_rejected = 0
        self.cache_hit = 0
        self.blocked = 0
        self.llm_calls = 0
        self.failed = 0
        self.extracted = 0

    def summary(self) -> dict[str, int]:
        return {
            "total": self.total,
            "prefilter_rejected": self.prefilter_rejected,
            "cache_hit": self.cache_hit,
            "blocked": self.blocked,
            "llm_calls": self.llm_calls,
            "failed": self.failed,
            "extracted": self.extracted,
        }


def _parse_note(
    data: dict[str, Any],
    session: Session,
    content_hash: str,
    model: str,
    prefilter_score: float,
) -> ExtractedNote:
    """把 LLM 返回的 JSON 转为 ExtractedNote。"""
    worthiness = data.get("blog_worthiness", 3)
    if not isinstance(worthiness, int) or worthiness < 1 or worthiness > 5:
        worthiness = 3
    tags = data.get("tags", [])
    if not isinstance(tags, list):
        tags = []
    tags = [str(t) for t in tags]

    return ExtractedNote(
        session_id=session.session_id,
        tool=session.tool,
        project=session.project,
        content_hash=content_hash,
        topic=str(data.get("topic", "")),
        problem=str(data.get("problem", "")),
        key_insights=str(data.get("key_insights", "")),
        key_code=str(data.get("key_code", "")),
        pitfalls=str(data.get("pitfalls", "")),
        blog_worthiness=worthiness,
        tags=tags,
        model=model,
        prefilter_score=prefilter_score,
        extracted_at=datetime.now(tz=timezone.utc),
    )


class Extractor:
    """萃取器。"""

    def __init__(
        self,
        storage: Storage,
        llm_client: LLMClient | None = None,
        terms: ProprietaryTerms | None = None,
        min_score: float | None = None,
        token_budget: int | None = None,
        chunk_size: int | None = None,
        progress_callback: Callable[[str], None] | None = None,
    ) -> None:
        self.storage = storage
        self.llm = llm_client or LLMClient()
        self.terms = terms or ProprietaryTerms.from_file(CONFIG.terms_path)
        self.min_score = min_score if min_score is not None else CONFIG.prefilter_min_score
        self.token_budget = token_budget if token_budget is not None else CONFIG.chunk_token_budget
        self.chunk_size = chunk_size if chunk_size is not None else CONFIG.chunk_size
        self.progress = progress_callback or (lambda _: None)
        self.stats = ExtractStats()

    def prefilter(self, session: Session) -> PrefilterResult:
        return score_session(session, min_score=self.min_score)

    def _finalize_note(self, note: ExtractedNote) -> ExtractedNote:
        """对 LLM 输出的笔记文本脱敏（防止模型脑补敏感词），并做最终自检。

        即便输入 turn.text 已脱敏，LLM 仍可能从上下文推测并输出专有词/域名，
        因此存库前对输出文本字段再脱敏一遍 + assert_clean，残留即抛 SensitiveDataLeak。
        """
        note.topic = desensitize_text(note.topic, self.terms)
        note.problem = desensitize_text(note.problem, self.terms)
        note.key_insights = desensitize_text(note.key_insights, self.terms)
        note.key_code = desensitize_text(note.key_code, self.terms)
        note.pitfalls = desensitize_text(note.pitfalls, self.terms)
        note.tags = [desensitize_text(t, self.terms) for t in note.tags]
        assert_clean(
            {
                "topic": note.topic,
                "problem": note.problem,
                "key_insights": note.key_insights,
                "key_code": note.key_code,
                "pitfalls": note.pitfalls,
                "tags": note.tags,
            },
            self.terms,
        )
        return note

    def _extract_session_with_llm(
        self,
        session: Session,
        prefilter_result: PrefilterResult,
    ) -> ExtractedNote:
        """调用 LLM 萃取单个会话（含分段逻辑）。"""
        content_hash = session.content_hash()
        chunks = chunk_session(session, self.token_budget, self.chunk_size)

        # 防御性脱敏自检：校验真正要送 LLM 的每一段 chunk.text
        for chunk in chunks:
            try:
                assert_clean(chunk.text, self.terms)
            except SensitiveDataLeak as e:
                self.progress(f"  [blocked] {session.session_id}: {e}")
                raise

        if len(chunks) == 1:
            self.progress(f"    -> single-shot ({chunks[0].estimated_tokens} est. tokens)")
            parsed = self.llm.complete(render_extraction_prompt(chunks[0].text))
            self.stats.llm_calls += 1
        else:
            self.progress(f"    -> map-reduce ({len(chunks)} chunks)")
            chunk_summaries: list[str] = []
            for chunk in chunks:
                summary = self.llm.complete(render_map_prompt(chunk.text))
                # map 阶段 LLM 返回任意 JSON/文本，提取可用字段或全文
                summary_text = (
                    summary.get("key_insights")
                    or summary.get("topic")
                    or summary.get("problem")
                    or str(summary)
                )
                chunk_summaries.append(summary_text)
                self.stats.llm_calls += 1
            parsed = self.llm.complete(render_reduce_prompt("\n\n".join(chunk_summaries)))
            self.stats.llm_calls += 1

        note = _parse_note(
            parsed,
            session,
            content_hash,
            model=self.llm.model,
            prefilter_score=prefilter_result.score,
        )
        note = self._finalize_note(note)
        self.progress(f"  [extracted] {session.session_id}")
        return note

    def extract_session(
        self,
        session: Session,
        force: bool = False,
        dry_run: bool = False,
    ) -> ExtractedNote | None:
        """萃取单个会话。dry_run 时只跑初筛，不调 LLM。"""
        prefilter_result = self.prefilter(session)
        if not prefilter_result.is_candidate:
            return None

        content_hash = session.content_hash()

        if dry_run:
            return ExtractedNote(
                session_id=session.session_id,
                tool=session.tool,
                project=session.project,
                content_hash=content_hash,
                topic="",
                problem="",
                key_insights="",
                key_code="",
                pitfalls="",
                blog_worthiness=0,
                tags=[],
                model="",
                prefilter_score=prefilter_result.score,
                extracted_at=datetime.now(tz=timezone.utc),
            )

        # 缓存检查
        cached = self.storage.get_cached_note(session.tool, session.session_id, content_hash)
        if cached and not force:
            return cached

        note = self._extract_session_with_llm(session, prefilter_result)
        self.storage.save_note(note)
        return note

    def run(
        self,
        sessions: list[Session],
        force: bool = False,
        dry_run: bool = False,
        limit: int | None = None,
    ) -> tuple[list[ExtractedNote], ExtractStats]:
        """批量萃取会话。"""
        self.stats = ExtractStats()
        notes: list[ExtractedNote] = []

        for session in sessions:
            self.stats.total += 1
            if limit is not None and self.stats.extracted >= limit:
                self.progress(f"  [limit-reached] stopped at {limit}")
                break

            prefilter_result = self.prefilter(session)
            if not prefilter_result.is_candidate:
                self.stats.prefilter_rejected += 1
                self.progress(
                    f"  [prefilter-rejected] {session.session_id}: score={prefilter_result.score:.1f}"
                )
                continue

            content_hash = session.content_hash()
            cached = self.storage.get_cached_note(session.tool, session.session_id, content_hash)
            if cached and not force and not dry_run:
                self.stats.cache_hit += 1
                self.progress(f"  [cache-hit] {session.session_id}")
                notes.append(cached)
                continue

            try:
                if dry_run:
                    note = self.extract_session(session, force=False, dry_run=True)
                    if note:
                        notes.append(note)
                        self.progress(
                            f"  [dry-run candidate] {session.session_id}: "
                            f"score={prefilter_result.score:.1f}, reasons={prefilter_result.reasons}"
                        )
                    continue

                note = self.extract_session(session, force=force, dry_run=False)
                if note:
                    notes.append(note)
                    self.stats.extracted += 1
            except SensitiveDataLeak:
                self.stats.blocked += 1
            except LLMError as e:
                self.progress(f"  [llm-failed] {session.session_id}: {e}")
                self.stats.failed += 1

        return notes, self.stats
