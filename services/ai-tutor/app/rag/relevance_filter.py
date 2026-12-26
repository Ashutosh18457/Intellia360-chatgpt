"""Relevance filtering, deterministic ranking, and overlap/duplicate reduction for retrieved chunks."""

from dataclasses import dataclass, field
import re

from app.schemas.vectors import VectorSearchHit

_MATH_TOKEN_RE = re.compile(r"[A-Za-z0-9²³½⅓⅔¼¾]+(?:[./=+\-×÷^][A-Za-z0-9²³]+)*")


def _normalized_text_key(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _token_signature(text: str) -> set[str]:
    """Preserve math tokens, numbers, and operators so distinct equations are not merged."""
    return {tok.lower() for tok in _MATH_TOKEN_RE.findall(text)}


_RERANK_STOPWORDS = frozenset({
    "what", "when", "where", "which", "how", "why", "who", "whom", "whose",
    "is", "are", "was", "were", "do", "does", "did", "can", "could", "will",
    "would", "should", "the", "and", "for", "with", "from", "that", "this",
    "explain", "define", "find", "calculate", "solve", "give", "show", "me",
})


def _query_terms(text: str) -> set[str]:
    return {
        tok.lower()
        for tok in _MATH_TOKEN_RE.findall(text)
        if len(tok) >= 2 and tok.lower() not in _RERANK_STOPWORDS
    }


def _hybrid_rerank_score(hit: VectorSearchHit, query_terms: set[str]) -> float:
    base = float(hit.score)
    if not query_terms:
        return base
    text_terms = _query_terms(hit.metadata.text)
    meta_terms = _query_terms(
        f"{hit.metadata.document_title} {hit.metadata.chapter} {hit.metadata.lesson} {hit.metadata.topic}"
    )
    text_overlap = len(query_terms & text_terms) / len(query_terms)
    meta_overlap = len(query_terms & meta_terms) / len(query_terms)
    return base + 0.08 * text_overlap + 0.06 * meta_overlap


def _jaccard_similarity(tokens_a: set[str], tokens_b: set[str]) -> float:
    if not tokens_a or not tokens_b:
        return 0.0
    union = tokens_a | tokens_b
    return len(tokens_a & tokens_b) / len(union)


def _trim_adjacent_word_overlap(prev_text: str, next_text: str, min_overlap_words: int = 8) -> str:
    """
    Trim repeated leading overlap between adjacent chunks of the same page/document
    without corrupting mathematical equations or leaving empty text.
    """
    prev_words = prev_text.split()
    next_words = next_text.split()
    max_check = min(len(prev_words), len(next_words), 60)
    matched_len = 0
    for k in range(max_check, min_overlap_words - 1, -1):
        if prev_words[-k:] == next_words[:k]:
            matched_len = k
            break

    if matched_len <= 0 or matched_len >= len(next_words):
        return next_text

    remainder = " ".join(next_words[matched_len:]).strip()
    if len(remainder.split()) < 3:
        return next_text
    # Guard against cutting the start of an inline equation right at the split boundary.
    if next_words[matched_len].startswith(("=", "+", "-", "*", "/", "^")):
        return next_text
    return remainder


@dataclass
class RelevanceFilterResult:
    """Filtered, deterministically ranked search hits plus rejection accounting."""

    accepted_hits: list[VectorSearchHit] = field(default_factory=list)
    rejected_below_threshold: int = 0
    rejected_duplicates: int = 0
    rejected_over_top_k: int = 0
    total_candidates: int = 0
    overlaps_trimmed: int = 0

    @property
    def rejected_count(self) -> int:
        return self.total_candidates - len(self.accepted_hits)


class RelevanceFilter:
    """
    Apply similarity threshold filtering, deterministic tie-breaking, exact/near-duplicate
    removal, and safe overlap trimming without distorting mathematical examples.
    """

    def __init__(
        self,
        *,
        near_duplicate_jaccard_threshold: float = 0.90,
    ) -> None:
        self.near_duplicate_jaccard_threshold = near_duplicate_jaccard_threshold

    def filter_and_rank(
        self,
        hits: list[VectorSearchHit],
        *,
        min_score: float,
        top_k: int,
        query_text: str | None = None,
    ) -> RelevanceFilterResult:
        total_candidates = len(hits)
        q_terms = _query_terms(query_text) if query_text else set()

        # Deterministic sort: hybrid score (when query_text supplied) or semantic score desc,
        # then document_id, page_number, chunk_index, chunk_id.
        ordered = sorted(
            hits,
            key=lambda h: (
                -round(_hybrid_rerank_score(h, q_terms) if float(h.score) >= min_score else float(h.score), 8),
                h.metadata.document_id,
                h.metadata.page_number,
                h.metadata.chunk_index,
                h.metadata.chunk_id,
            ),
        )

        above_threshold: list[VectorSearchHit] = []
        rejected_below = 0
        for hit in ordered:
            if float(hit.score) < min_score:
                rejected_below += 1
                continue
            above_threshold.append(hit)

        seen_hashes: set[str] = set()
        seen_texts: set[str] = set()
        accepted_sigs: list[tuple[str, set[str]]] = []
        deduped: list[VectorSearchHit] = []
        rejected_dup = 0

        for hit in above_threshold:
            norm_key = _normalized_text_key(hit.metadata.text)
            if hit.metadata.content_hash in seen_hashes or norm_key in seen_texts:
                rejected_dup += 1
                continue

            sig = _token_signature(hit.metadata.text)
            is_near_dup = False
            for prev_doc_id, prev_sig in accepted_sigs:
                if prev_doc_id == hit.metadata.document_id:
                    sim = _jaccard_similarity(sig, prev_sig)
                    if sim >= self.near_duplicate_jaccard_threshold:
                        is_near_dup = True
                        break
            if is_near_dup:
                rejected_dup += 1
                continue

            seen_hashes.add(hit.metadata.content_hash)
            seen_texts.add(norm_key)
            accepted_sigs.append((hit.metadata.document_id, sig))
            deduped.append(hit)

        selected = deduped[:top_k]
        rejected_over_k = max(0, len(deduped) - len(selected))

        # Trim repeated sliding-window overlap only between adjacent chunks from the same doc & page
        overlaps_trimmed = 0
        trimmed_hits: list[VectorSearchHit] = []
        accepted_by_doc_page_idx: dict[tuple[str, int, int], str] = {
            (
                h.metadata.document_id,
                h.metadata.page_number,
                h.metadata.chunk_index,
            ): h.metadata.text
            for h in selected
        }

        for hit in selected:
            prev_text = accepted_by_doc_page_idx.get(
                (hit.metadata.document_id, hit.metadata.page_number, hit.metadata.chunk_index - 1)
            )
            if prev_text:
                cleaned = _trim_adjacent_word_overlap(prev_text, hit.metadata.text)
                if cleaned != hit.metadata.text:
                    overlaps_trimmed += 1
                    updated_meta = hit.metadata.model_copy(update={"text": cleaned})
                    trimmed_hits.append(hit.model_copy(update={"metadata": updated_meta}))
                    continue
            trimmed_hits.append(hit)

        return RelevanceFilterResult(
            accepted_hits=trimmed_hits,
            rejected_below_threshold=rejected_below,
            rejected_duplicates=rejected_dup,
            rejected_over_top_k=rejected_over_k,
            total_candidates=total_candidates,
            overlaps_trimmed=overlaps_trimmed,
        )
