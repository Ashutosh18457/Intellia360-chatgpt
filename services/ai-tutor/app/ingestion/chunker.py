"""Tokenizer-aware chunking using the all-MiniLM-L6-v2 Hugging Face tokenizer."""

from functools import lru_cache
import hashlib
import re
import uuid

from huggingface_hub import hf_hub_download
from tokenizers import Tokenizer

from app.schemas.knowledge import (
    DocumentMetadataInput,
    ExtractedPage,
    KnowledgeChunk,
)

# Split sentences only after punctuation followed by whitespace and a likely sentence start,
# preserving decimals like 3.14 or 0.75.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\[\"'#])")


@lru_cache(maxsize=4)
def load_hf_tokenizer(model_id: str, revision: str | None = None) -> Tokenizer:
    """
    Load only tokenizer.json for the configured model (no model weights downloaded).

    Padding and truncation are explicitly disabled because all-MiniLM-L6-v2's
    tokenizer.json ships with default padding/truncation at 128 tokens.
    """
    try:
        tokenizer_path = hf_hub_download(
            repo_id=model_id,
            filename="tokenizer.json",
            revision=revision,
            local_files_only=True,
        )
    except Exception:
        tokenizer_path = hf_hub_download(
            repo_id=model_id,
            filename="tokenizer.json",
            revision=revision,
        )

    tokenizer = Tokenizer.from_file(tokenizer_path)
    tokenizer.no_padding()
    tokenizer.no_truncation()
    return tokenizer


class TokenizerChunker:
    """Splits cleaned pages into deterministic, grade-isolated token-bounded chunks."""

    def __init__(
        self,
        *,
        tokenizer: Tokenizer | None = None,
        model_id: str = "sentence-transformers/all-MiniLM-L6-v2",
        model_revision: str | None = None,
        target_chunk_size: int = 200,
        chunk_overlap: int = 40,
        max_sequence_length: int = 256,
    ) -> None:
        if target_chunk_size < 1:
            raise ValueError("target_chunk_size must be >= 1.")
        if target_chunk_size > max_sequence_length:
            raise ValueError("target_chunk_size must not exceed max_sequence_length.")
        if chunk_overlap < 0 or chunk_overlap >= target_chunk_size:
            raise ValueError("chunk_overlap must be >= 0 and < target_chunk_size.")

        self.tokenizer = tokenizer or load_hf_tokenizer(model_id, revision=model_revision)
        self.tokenizer.no_padding()
        self.tokenizer.no_truncation()
        self.target_chunk_size = target_chunk_size
        self.chunk_overlap = chunk_overlap
        self.max_sequence_length = max_sequence_length

    def count_tokens(self, text: str) -> int:
        """Count tokens including model special tokens ([CLS], [SEP])."""
        if not text.strip():
            return 0
        return len(self.tokenizer.encode(text, add_special_tokens=True).ids)

    def _split_oversized_unit(self, text: str) -> list[str]:
        """Split a single long unit using word boundaries and token counts."""
        words = text.split()
        if not words:
            return []

        parts: list[str] = []
        current_words: list[str] = []

        for word in words:
            candidate_words = [*current_words, word]
            candidate = " ".join(candidate_words)
            if self.count_tokens(candidate) <= self.target_chunk_size:
                current_words = candidate_words
                continue

            if current_words:
                parts.append(" ".join(current_words))
                overlap_words = self._tail_words_for_overlap(current_words)
                current_words = [*overlap_words, word]
                while len(current_words) > 1 and self.count_tokens(" ".join(current_words)) > self.target_chunk_size:
                    current_words.pop(0)
            else:
                # Single ultra-long token (e.g., unbroken string): slice by character midpoint safely.
                parts.extend(self._slice_single_token(word))
                current_words = []

        if current_words:
            parts.append(" ".join(current_words))
        return parts

    def _slice_single_token(self, token_text: str) -> list[str]:
        """Split an unbroken string with no spaces so it stays under max_sequence_length."""
        pieces: list[str] = []
        remaining = token_text
        while remaining:
            if self.count_tokens(remaining) <= self.target_chunk_size:
                pieces.append(remaining)
                break
            low, high = 1, len(remaining)
            best = 1
            while low <= high:
                mid = (low + high) // 2
                if self.count_tokens(remaining[:mid]) <= self.target_chunk_size:
                    best = mid
                    low = mid + 1
                else:
                    high = mid - 1
            pieces.append(remaining[:best])
            remaining = remaining[best:]
        return pieces

    def _tail_words_for_overlap(self, words: list[str]) -> list[str]:
        if self.chunk_overlap <= 0 or not words:
            return []
        selected: list[str] = []
        for word in reversed(words):
            trial = [word, *selected]
            if self.count_tokens(" ".join(trial)) > self.chunk_overlap + 2:
                break
            selected = trial
        return selected

    def _split_page_into_units(self, page_text: str) -> list[str]:
        """Split a page into paragraphs, then sentences/lines, keeping units <= target_chunk_size."""
        units: list[str] = []
        paragraphs = [p.strip() for p in re.split(r"\n{2,}", page_text) if p.strip()]

        for paragraph in paragraphs:
            if self.count_tokens(paragraph) <= self.target_chunk_size:
                units.append(paragraph)
                continue

            # Prefer explicit line breaks first (headings, equations, Q&A lines), then sentences.
            lines = [ln.strip() for ln in paragraph.split("\n") if ln.strip()]
            for line in lines:
                if self.count_tokens(line) <= self.target_chunk_size:
                    units.append(line)
                    continue

                sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(line) if s.strip()]
                for sentence in sentences:
                    if self.count_tokens(sentence) <= self.target_chunk_size:
                        units.append(sentence)
                    else:
                        units.extend(self._split_oversized_unit(sentence))

        return units

    def _overlap_tail_text(self, chunk_text: str) -> str:
        """Extract up to chunk_overlap tokens from the end of chunk_text along word boundaries."""
        if self.chunk_overlap <= 0:
            return ""
        words = chunk_text.split()
        if not words:
            return ""
        tail_words: list[str] = []
        for word in reversed(words):
            trial = [word, *tail_words]
            if self.count_tokens(" ".join(trial)) > self.chunk_overlap + 2:
                break
            tail_words = trial
        return " ".join(tail_words)

    def _chunk_single_page(self, page_text: str) -> list[str]:
        """Pack semantic units on one page into overlapping token-bounded chunks."""
        units = self._split_page_into_units(page_text)
        if not units:
            return []

        chunks: list[str] = []
        current_units: list[str] = []
        overlap_prefix = ""

        def _render(prefix: str, items: list[str]) -> str:
            body = "\n\n".join(items)
            return f"{prefix}\n{body}".strip() if prefix else body

        for unit in units:
            candidate = _render(overlap_prefix, [*current_units, unit])
            if self.count_tokens(candidate) <= self.target_chunk_size:
                current_units.append(unit)
                continue

            # If overlap_prefix alone pushed a single unit over target, shrink overlap_prefix first.
            if not current_units and overlap_prefix:
                words = overlap_prefix.split()
                while words:
                    words.pop(0)
                    shrunk = " ".join(words)
                    if self.count_tokens(_render(shrunk, [unit])) <= self.target_chunk_size:
                        overlap_prefix = shrunk
                        current_units = [unit]
                        break
                if current_units:
                    continue
                overlap_prefix = ""

            if current_units:
                completed = _render(overlap_prefix, current_units)
                chunks.append(completed)
                overlap_prefix = self._overlap_tail_text(completed)
                current_units = []

                # Verify overlap + next unit fits; trim overlap from the left if needed.
                if overlap_prefix:
                    words = overlap_prefix.split()
                    while words and self.count_tokens(_render(" ".join(words), [unit])) > self.target_chunk_size:
                        words.pop(0)
                    overlap_prefix = " ".join(words)

                current_units = [unit]
            else:
                chunks.append(unit)
                overlap_prefix = self._overlap_tail_text(unit)

        if current_units:
            chunks.append(_render(overlap_prefix, current_units))

        # Hard safety assertion: never emit empty chunks or chunks exceeding max_sequence_length.
        verified: list[str] = []
        for chunk in chunks:
            stripped = chunk.strip()
            if not stripped:
                continue
            token_len = self.count_tokens(stripped)
            if token_len > self.max_sequence_length:
                raise ValueError(
                    f"Chunk exceeded model max sequence length ({token_len} > {self.max_sequence_length})."
                )
            verified.append(stripped)
        return verified

    def chunk_pages(
        self,
        pages: list[ExtractedPage],
        *,
        metadata: DocumentMetadataInput,
        page_metadata: dict[int, DocumentMetadataInput] | None = None,
    ) -> list[KnowledgeChunk]:
        """Chunk cleaned pages into deterministic KnowledgeChunk records."""
        knowledge_chunks: list[KnowledgeChunk] = []
        chunk_index = 0

        for page in pages:
            page_text = (page.cleaned_text or "").strip()
            if not page_text:
                continue

            active_meta = (
                page_metadata.get(page.page_number, metadata)
                if page_metadata is not None
                else metadata
            )
            page_chunks = self._chunk_single_page(page_text)
            for chunk_text in page_chunks:
                token_count = self.count_tokens(chunk_text)
                content_hash = hashlib.sha256(chunk_text.encode("utf-8")).hexdigest()
                deterministic_seed = (
                    f"{active_meta.grade}:{active_meta.document_id}:"
                    f"{page.page_number}:{chunk_index}:{content_hash}"
                )
                chunk_id = str(uuid.uuid5(uuid.NAMESPACE_URL, deterministic_seed))

                knowledge_chunks.append(
                    KnowledgeChunk(
                        document_id=active_meta.document_id,
                        document_title=active_meta.document_title,
                        grade=active_meta.grade,
                        subject=active_meta.subject,
                        chapter=active_meta.chapter,
                        lesson=active_meta.lesson,
                        topic=active_meta.topic,
                        page_number=page.page_number,
                        chunk_id=chunk_id,
                        chunk_index=chunk_index,
                        content_hash=content_hash,
                        token_count=token_count,
                        text=chunk_text,
                    )
                )
                chunk_index += 1

        return knowledge_chunks
