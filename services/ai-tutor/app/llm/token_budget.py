"""Provider-specific generation token budget verification and lossless context reduction."""

from collections.abc import Callable
import inspect

from app.config import Settings, get_settings
from app.llm.base import LLMProvider
from app.schemas.generation import BuiltPrompt
from app.schemas.llm import TokenBudgetCheckResult, TokenCountSource
from app.schemas.retrieval import RetrievedChunkRecord, SourceCitation

_SCHEMA_RESPONSE_OVERHEAD_TOKENS = 180


def fit_prompt_within_budget(
    *,
    provider: LLMProvider,
    settings: Settings | None = None,
    chunks: list[RetrievedChunkRecord],
    build_for_chunks: Callable[[list[RetrievedChunkRecord]], tuple[BuiltPrompt, list[SourceCitation]]],
    timeout_seconds: float | None = None,
) -> tuple[BuiltPrompt | None, list[RetrievedChunkRecord], list[SourceCitation], TokenBudgetCheckResult]:
    """
    Validate full generation prompt budget (system + metadata + question + context + schema + output).

    If total input tokens exceed the provider's allowed budget, drop lower-priority complete
    context chunks from the end while keeping citations strictly aligned and never truncating
    mathematical expressions mid-chunk.
    """
    active = settings or get_settings()
    reserved_out = active.LLM_MAX_OUTPUT_TOKENS
    effective_max_input = max(
        128,
        min(
            active.LLM_MAX_INPUT_TOKENS,
            provider.max_context_window_tokens - reserved_out,
        ),
    )

    working_chunks = list(chunks)
    warnings: list[str] = []
    last_count = 0
    last_source: TokenCountSource = "not_applicable"

    while working_chunks:
        prompt, aligned_citations = build_for_chunks(working_chunks)
        count_sig = inspect.signature(provider.count_input_tokens)
        if timeout_seconds is not None and "timeout_seconds" in count_sig.parameters:
            raw_input_tokens, count_source = provider.count_input_tokens(  # type: ignore[call-arg]
                system_instruction=prompt.system_instruction,
                user_message=prompt.user_message,
                timeout_seconds=timeout_seconds,
            )
        else:
            raw_input_tokens, count_source = provider.count_input_tokens(
                system_instruction=prompt.system_instruction,
                user_message=prompt.user_message,
            )
        total_input_tokens = raw_input_tokens + _SCHEMA_RESPONSE_OVERHEAD_TOKENS
        last_count = total_input_tokens
        last_source = count_source

        if total_input_tokens <= effective_max_input:
            if len(working_chunks) < len(chunks):
                dropped = len(chunks) - len(working_chunks)
                warnings.append(
                    f"Removed {dropped} lower-priority complete chunk(s) to satisfy "
                    f"{provider.provider_name} input token budget ({total_input_tokens} <= {effective_max_input})."
                )
            return (
                prompt,
                working_chunks,
                aligned_citations,
                TokenBudgetCheckResult(
                    fits=True,
                    estimated_input_tokens=total_input_tokens,
                    token_count_source=count_source,
                    max_input_tokens=effective_max_input,
                    reserved_output_tokens=reserved_out,
                    schema_overhead_tokens=_SCHEMA_RESPONSE_OVERHEAD_TOKENS,
                    warnings=warnings,
                ),
            )

        # Drop lowest-priority complete chunk from the end; never split mid-chunk.
        working_chunks.pop()

    warnings.append(
        f"Context + prompt tokens ({last_count}) exceeded {provider.provider_name} "
        f"input budget ({effective_max_input}); abstaining safely without partial truncation."
    )
    return (
        None,
        [],
        [],
        TokenBudgetCheckResult(
            fits=False,
            estimated_input_tokens=last_count,
            token_count_source=last_source,
            max_input_tokens=effective_max_input,
            reserved_output_tokens=reserved_out,
            schema_overhead_tokens=_SCHEMA_RESPONSE_OVERHEAD_TOKENS,
            warnings=warnings,
        ),
    )
