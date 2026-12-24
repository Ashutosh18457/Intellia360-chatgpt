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
   ├─ 3. QueryProcessor + deterministic arithmetic concept expansion (+, -, *, /)
   ├─ 4. Authoritative DocumentRegistry check + Grade-Isolated Qdrant search (min_score = 0.65)
   ├─ 5. Retrieved operation-evidence check + ContextBuilder (nonce-fenced untrusted data)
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
  - Resets cleanly on `POST /api/student/ai-tutor/reset` or student grade updates (`PATCH /api/student/me`, `PATCH /api/student/grade`).
  - Monotonic `epoch` and `seq` checks discard late/stale responses arriving after a reset, grade switch, or newer turn.
  - Currently bounded to `500` conversation buckets and `30`-minute idle TTL in process-local memory (see `DEPLOYMENT.md` for AWS multi-instance Redis/DB requirements).
- **Student UI (`apps/frontend/src/components/student/StickyBottomContainer.tsx`):**
  - Preserves the original bottom-right gamified widget (`430px` compact) and expandable full-screen mode (`100vw × 100dvh`), keeping messages and unsent drafts across compact ↔ full-screen and close ↔ reopen while hiding Curriculum Sources, citation labels, and the Current Lesson header badge.

---

## 3. Retrieval, Arithmetic Expansion & Safety Controls

- **Grade & Dataset-Tier Isolation:**
  - Each grade maps strictly to its dedicated Qdrant collection (`intellia_kb_grade1` .. `intellia_kb_grade12`) paired with `DocumentRegistry` active version and allowed `dataset_tier` filtering.
  - Empty grades return `knowledge_base_empty` immediately (`0` embedding or LLM API calls).
- **Deterministic Arithmetic Concept Expansion (`app/rag/math_query_expansion.py`):**
  - Recognizes clean `+`, `-`, `*`/`×`, `/`/`÷` calculation queries and expands **only the query embedding text** with concept vocabulary (`addition`, `subtraction`, `multiplication`, `division`) in a **single** embedding call, while keeping `normalized_question` unmodified for `PromptBuilder`.
  - Rejects expansion on queries containing prompt-injection keywords, secret probes, cross-grade overrides, or unsupported higher-math domains (`calculus`, `trigonometry`, etc.).
  - `chunks_support_arithmetic_operations` requires explicit curriculum evidence in the retrieved grade chunks before invoking the LLM (e.g., Grade 1 supports `+`/`-` and abstains cleanly on formal division `12 / 4`, whereas Grade 2 supports division).
- **Strict Grounding & Security (`app/generation/`):**
  - Prompts wrap curriculum chunks and conversation history inside single-use nonce delimiters (`<<<EXCERPT_<nonce>>>>`).
  - `AnswerValidator` and `GroundingValidator` reject empty/oversized answers, fabricated citations/pages/chapters/lessons, API key leaks, disallowed external URLs, and arithmetic contradictions (exact `Fraction` AST evaluator).
