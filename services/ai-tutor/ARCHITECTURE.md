# Intellia AI Tutor — System Architecture

## 1. End-to-End Request Flow

```text
Student Browser (StickyBottomContainer)
   │  HTTPS + session cookie (no untrusted history forwarded to Python)
   ▼
Next.js Website Backend (POST /api/student/ai-tutor)
   ├─ 1. Session & role check (requireStudentSession)
   ├─ 2. Database-authoritative grade resolution (studentGrade) & lock check
   ├─ 3. Membership & atomic daily quota reservation (refunded once on transient failures)
   ├─ 4. Server-managed memory snapshot: key=(userId, verifiedGrade, conversationId), max 3 pairs
   └─ 5. Signed internal request (HMAC-SHA256 timestamp.nonce.method.path.sha256(body))
   ▼
Python AI Tutor (POST /v1/tutor/ask)
   ├─ 1. HMAC signature, clock-skew & single-use nonce replay check
   ├─ 2. Conversational / Identity Router (greeting, creator, gratitude -> instant HTTP 200)
   ├─ 3. QueryProcessor: context-aware follow-up topic resolution (prior safe user turns) & arithmetic expansion (+, -, *, /)
   ├─ 4. Authoritative DocumentRegistry check + empty-KB / missing-topic clarification gating
   ├─ 5. Grade-Isolated Qdrant search (min_score = 0.65) & retrieved operation-evidence check + ContextBuilder
   ├─ 6. PromptBuilder -> Gemini / Groq structured JSON output (no cross-provider fallback)
   └─ 7. AnswerValidator + GroundingValidator (citations, page/lesson refs, AST math check)
```

---

## 2. Website Backend Integration & Memory Architecture

- **Client Wrapper (`apps/backend/src/lib/ai/pythonTutorClient.ts`):**
  - Enforces server-only execution, URL hygiene, redirect rejection (`redirect: "error"`), strict end-to-end timeouts (`AI_TUTOR_REQUEST_TIMEOUT_MS`), response byte caps, and Zod schema validation matching `request_id`, `verified_selected_grade`, citation grades, and HTTP-vs-application status parity.
- **Conversation Memory (`apps/backend/src/lib/ai/tutorMemory.ts`):**
  - Stores at most **3 complete question-answer exchanges** (`6` turns, `1000` chars per message, `4000` chars total) strictly isolated by `(userId, verifiedGrade, conversationId)`.
  - Only `"success"` and `"conversational_response"` outcomes commit to memory; inline citation tags (`[S1]`, `[S2]`) are stripped from stored assistant text so old citations never masquerade as fresh grounding evidence.
  - Resets cleanly on `POST /api/student/ai-tutor/reset`, student grade updates (`PATCH /api/student/me`, `PATCH /api/student/grade`), or user logout (`POST /api/auth/logout` via `session.sub`).
  - Monotonic `epoch` and `seq` checks discard late/stale responses arriving after a reset, grade switch, logout/re-login, or newer turn.
  - **Three-exchange memory limitation:** Because at most 3 completed exchanges are stored (`30`-minute idle TTL, `500` bucket cap in process-local memory — see `DEPLOYMENT.md` for AWS multi-instance Redis/DB requirements), older topics expire after 3 continuous follow-up turns; subsequent topicless follow-ups request clarification rather than fabricating context.
- **Student UI (`apps/frontend/src/components/student/StickyBottomContainer.tsx`, `StickyBottomContainer.css`):**
  - Preserves the original bottom-right gamified widget (`430px` compact) and expandable full-screen mode (`100vw × 100dvh`), adding a **full-screen-only temporary sidebar** (**New Chat**, **Recent Chats**, collapse/expand) backed strictly by React state (no MongoDB, `localStorage`, or `sessionStorage`).
  - Preserves visible history across sidebar collapse and compact ↔ full-screen toggles; closing with **X** clears visible active & Recent Chats history while retaining `conversationId` for 3-exchange server continuity; **New Chat**, grade switch, and logout clear both visible history and server memory while epoch refs drop stale in-flight responses.
  - Retains hidden Curriculum Sources, hidden inline citation labels, and hidden Current Lesson header badge.

---

## 3. Retrieval, Arithmetic Expansion & Safety Controls

- **Grade & Dataset-Tier Isolation:**
  - Each grade maps strictly to its dedicated Qdrant collection (`intellia_kb_grade1` .. `intellia_kb_grade12`) paired with `DocumentRegistry` active version and allowed `dataset_tier` filtering.
  - Empty grades return `knowledge_base_empty` immediately (`0` embedding or LLM API calls).
- **Context-Aware Follow-Up Retrieval (`app/rag/conversation_query_builder.py`):**
  - Recognizes standalone topicless follow-ups (e.g., *"Give me an example."*, *"Give me another example."*, *"Explain it more simply."*, *"Tell me more."*, *"How does it work?"*, *"Why?"*, *"Can you explain again?"*) using deterministic full-utterance matching (no LLM query-rewriting calls).
  - Scans only prior `user` turns newest-to-oldest within the 3-exchange window so previous assistant replies never serve as trusted curriculum evidence, and skips benign greetings while stopping fail-closed if untrusted/prompt-injection/cross-grade patterns appear in history.
  - Preserves `normalized_question` unmodified for `PromptBuilder`, expands prior arithmetic topics via `expand_arithmetic_retrieval_query`, prioritizes any new topic introduced by the student, and short-circuits to a clarification prompt (`insufficient_context`, `FOLLOW_UP_NEEDS_TOPIC`, `0` embedding/LLM calls) when no reliable topic remains in memory (after empty-KB checks).
- **Deterministic Arithmetic Concept Expansion (`app/rag/math_query_expansion.py`):**
  - Recognizes clean `+`, `-`, `*`/`×`, `/`/`÷` calculation queries and expands **only the query embedding text** with concept vocabulary (`addition`, `subtraction`, `multiplication`, `division`) in a **single** embedding call, while keeping `normalized_question` unmodified for `PromptBuilder`.
  - Rejects expansion on queries containing prompt-injection keywords, secret probes, cross-grade overrides, or unsupported higher-math domains (`calculus`, `trigonometry`, etc.).
  - `chunks_support_arithmetic_operations` requires explicit curriculum evidence in the retrieved grade chunks before invoking the LLM (e.g., Grade 1 supports `+`/`-` and abstains cleanly on formal division `12 / 4`, whereas Grade 2 supports division).
- **Strict Grounding & Security (`app/generation/`):**
  - Prompts wrap curriculum chunks and conversation history inside single-use nonce delimiters (`<<<EXCERPT_<nonce>>>>`).
  - `AnswerValidator` and `GroundingValidator` reject empty/oversized answers, fabricated citations/pages/chapters/lessons, API key leaks, disallowed external URLs, and arithmetic contradictions (exact `Fraction` AST evaluator).
