"""Tests for provider-specific token budgeting and lossless lower-priority chunk eviction."""

from app.config import Settings
from app.generation.prompt_builder import PromptBuilder
from app.llm.base import LLMProvider
from app.llm.token_budget import fit_prompt_within_budget
from app.rag.citation_builder import build_citations
from app.rag.context_builder import ContextBuilder
from app.schemas.generation import GenerationRequest
from app.schemas.llm import LLMProviderName, LLMProviderResponse, LLMTokenUsage, StructuredLLMOutput, TokenCountSource
from app.schemas.retrieval import RetrievalResponse, RetrievedChunkRecord
from app.schemas.vectors import VectorRecordMetadata, VectorSearchHit


class _BudgetTestProvider(LLMProvider):
    provider_name: LLMProviderName = "gemini"
    model_name = "gemini-3.5-flash-lite"
    max_context_window_tokens = 20000
    supports_native_token_count = True

    def count_input_tokens(self, *, system_instruction: str, user_message: str) -> tuple[int, TokenCountSource]:
        return len((system_instruction + " " + user_message).split()), "gemini_native"

    def generate_structured(self, **kwargs) -> LLMProviderResponse:
        return LLMProviderResponse(
            provider="gemini",
            model=self.model_name,
            raw_text="{}",
            parsed=StructuredLLMOutput(status="insufficient_context", answer="none", citation_ids=[]),
            usage=LLMTokenUsage(),
            token_count_source="gemini_native",
        )


def _chunk(idx: int, words_count: int) -> RetrievedChunkRecord:
    text = f"Math concept {idx}: " + " ".join(f"w{j}" for j in range(words_count))
    return RetrievedChunkRecord(
        citation_id=f"S{idx}",
        document_id=f"doc-{idx}",
        document_title=f"Doc {idx}",
        document_version=1,
        grade=5,
        subject="math",
        chapter="C1",
        lesson="L1",
        topic="Fractions",
        page_number=idx,
        chunk_id=f"chk-{idx}",
        chunk_index=idx - 1,
        content_hash="a" * 64,
        text=text,
        similarity_score=0.90 - idx * 0.05,
        token_count=words_count + 3,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimension=768,
    )


def _to_hit(c: RetrievedChunkRecord) -> VectorSearchHit:
    return VectorSearchHit(
        point_id=c.chunk_id,
        score=c.similarity_score,
        metadata=VectorRecordMetadata(
            document_id=c.document_id,
            document_title=c.document_title,
            grade=f"grade{c.grade}",  # type: ignore[arg-type]
            subject=c.subject,
            chapter=c.chapter,
            lesson=c.lesson,
            topic=c.topic,
            page_number=c.page_number,
            chunk_id=c.chunk_id,
            chunk_index=c.chunk_index,
            content_hash=c.content_hash,
            token_count=c.token_count,
            text=c.text,
            embedding_provider=c.embedding_provider,
            embedding_model=c.embedding_model,
            embedding_dimension=c.embedding_dimension,
            indexed_at="2026-12-05T00:00:00+00:00",
            document_version=1,
            is_active=True,
        ),
    )


def test_token_budget_drops_lower_priority_complete_chunks_and_keeps_citations_aligned() -> None:
    settings = Settings(
        _env_file=None,
        LLM_MAX_INPUT_TOKENS=512,
        LLM_MAX_OUTPUT_TOKENS=128,
    )
    provider = _BudgetTestProvider()
    pb = PromptBuilder(system_prompt="Be grounded in curriculum.")
    cb = ContextBuilder(settings=settings)
    req = GenerationRequest(question="What is fraction addition?", verified_selected_grade=5)
    c1, c2 = _chunk(1, 20), _chunk(2, 220)
    retrieval = RetrievalResponse(
        request_id="r1",
        status="success",
        verified_grade=5,
        normalized_question=req.question,
        retrieved_chunks=[c1, c2],
        similarity_threshold=0.65,
    )

    def _build(sub: list[RetrievedChunkRecord]):
        ctx = cb.build([_to_hit(x) for x in sub])
        cits = build_citations(ctx.accepted_chunks)
        return pb.build(request=req, retrieval=retrieval, chunks=ctx.accepted_chunks, context_text=ctx.context_text), cits

    prompt, kept_chunks, kept_cits, res = fit_prompt_within_budget(
        provider=provider,
        settings=settings,
        chunks=[c1, c2],
        build_for_chunks=_build,
    )
    assert res.fits is True
    assert prompt is not None
    assert [c.document_id for c in kept_chunks] == ["doc-1"]
    assert [c.citation_id for c in kept_cits] == ["S1"]
    assert res.warnings


def test_token_budget_abstains_cleanly_if_even_top_chunk_exceeds_limit() -> None:
    settings = Settings(_env_file=None, LLM_MAX_INPUT_TOKENS=512, LLM_MAX_OUTPUT_TOKENS=128)
    provider = _BudgetTestProvider()
    provider.max_context_window_tokens = 380  # effective_max_input = 380 - 128 = 252
    pb = PromptBuilder(system_prompt="Be grounded.")
    cb = ContextBuilder(settings=settings)
    req = GenerationRequest(question="What is 1/2?", verified_selected_grade=5)
    huge = _chunk(1, 240)
    retrieval = RetrievalResponse(
        request_id="r2",
        status="success",
        verified_grade=5,
        normalized_question=req.question,
        retrieved_chunks=[huge],
        similarity_threshold=0.65,
    )

    def _build(sub: list[RetrievedChunkRecord]):
        ctx = cb.build([_to_hit(x) for x in sub])
        return pb.build(request=req, retrieval=retrieval, chunks=ctx.accepted_chunks, context_text=ctx.context_text), build_citations(ctx.accepted_chunks)

    prompt, kept_chunks, kept_cits, res = fit_prompt_within_budget(
        provider=provider,
        settings=settings,
        chunks=[huge],
        build_for_chunks=_build,
    )
    assert res.fits is False
    assert prompt is None and kept_chunks == [] and kept_cits == []


def test_token_budget_preserves_multilingual_math_and_large_metadata_without_mid_chunk_truncation() -> None:
    settings = Settings(_env_file=None, LLM_MAX_INPUT_TOKENS=512, LLM_MAX_OUTPUT_TOKENS=128)
    provider = _BudgetTestProvider()
    pb = PromptBuilder(system_prompt="Be grounded.")
    cb = ContextBuilder(settings=settings)
    req = GenerationRequest(
        question="¿Cómo se suma 3/4 + 1/2 paso a paso?",
        verified_selected_grade=5,
        chapter="Chapter 2: " + ("Fractions " * 8),
        lesson="Lesson 3: Least Common Denominator",
        topic="Equivalent Fractions",
    )
    math_chunk = _chunk(1, 20)
    math_chunk.text = "Para sumar 3/4 + 1/2: 1/2 = 2/4 y 3/4 + 2/4 = 5/4 = 1 1/4."
    math_chunk.token_count = 16
    overflow_chunk = _chunk(2, 220)
    retrieval = RetrievalResponse(
        request_id="r3",
        status="success",
        verified_grade=5,
        normalized_question=req.question,
        retrieved_chunks=[math_chunk, overflow_chunk],
        similarity_threshold=0.65,
    )

    def _build(sub: list[RetrievedChunkRecord]):
        ctx = cb.build([_to_hit(x) for x in sub])
        return pb.build(request=req, retrieval=retrieval, chunks=ctx.accepted_chunks, context_text=ctx.context_text), build_citations(ctx.accepted_chunks)

    prompt, kept_chunks, kept_cits, res = fit_prompt_within_budget(
        provider=provider,
        settings=settings,
        chunks=[math_chunk, overflow_chunk],
        build_for_chunks=_build,
    )
    assert res.fits is True
    assert prompt is not None
    assert len(kept_chunks) == 1
    assert "3/4 + 2/4 = 5/4 = 1 1/4" in prompt.user_message  # Math expression preserved completely
    assert [c.citation_id for c in kept_cits] == ["S1"]
    assert res.schema_overhead_tokens == 180
    assert res.reserved_output_tokens == 128
