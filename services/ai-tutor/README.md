# Intellia AI Tutor — Python Microservice (`services/ai-tutor`)

Independent Python 3.12+ FastAPI RAG microservice powering the **Intellia360 AI Tutor**.

> **Current Status (Phase 10.2 — Handover Ready):** Implements deterministic conversational/identity routing, context-aware follow-up RAG retrieval (`conversation_query_builder.py`), arithmetic concept query expansion, grade-isolated Qdrant retrieval (`RETRIEVAL_MIN_SCORE=0.65`), Gemini embeddings (`gemini-embedding-001`, `768` dims), grounded generation (`gemini-3.5-flash-lite` + optional Groq provider), HMAC-SHA256 internal authentication, server-managed 3-exchange memory, and the full-screen temporary AI Tutor conversation sidebar (`StickyBottomContainer.tsx`).

See also:
- [ARCHITECTURE.md](./ARCHITECTURE.md) — Pipeline design, isolation, memory, and arithmetic retrieval.
- [DEPLOYMENT.md](./DEPLOYMENT.md) — Local development vs AWS multi-instance production setup.
- [HANDOVER.md](./HANDOVER.md) — Verified test metrics, known limitations, and DevOps checklist.

---

## Folder Structure

```text
services/ai-tutor/
├── app/
│   ├── main.py                      # FastAPI entrypoint, structured JSON logs, lifespan
│   ├── config.py                    # Pydantic settings & production fail-closed validators
│   ├── api/
│   │   ├── dependencies.py          # HMAC-SHA256 verification, nonce replay & payload limits
│   │   ├── health.py                # /health/live and /health/ready diagnostics
│   │   └── tutor.py                 # Internal POST /v1/tutor/ask endpoint & concurrency bounds
│   ├── conversation/                # Rule-based greetings & Intellia identity router
│   ├── rag/                         # Embedder, Qdrant store, context-aware & arithmetic queries, retriever
│   ├── llm/                         # Gemini / Groq provider adapters & token budgeting
│   ├── generation/                  # Prompt builder, answer/grounding/safety validators
│   ├── ingestion/                   # Extractor, cleaner, chunker, registry, CLI pipeline
│   └── schemas/                     # Strict Pydantic contracts
├── knowledge_base/
│   ├── documents/                   # Ignored local curriculum PDFs (empty .gitkeep dirs in Git)
│   └── manifests/                   # Curriculum preparation manifests (no PDF binaries)
├── prompts/
│   └── student_tutor_system.txt     # Grounding, language, citation & refusal instructions
├── scripts/                         # Preparation, ingestion, inspection & eval CLIs
├── tests/                           # 306 automated offline/mocked unit & integration tests
├── .env.example                     # Safe configuration template (no real secrets)
├── docker-compose.yml               # Optional local Qdrant Server container
└── pyproject.toml                   # Python >=3.12 package & dependency manifest
```

---

## Python & Dependency Setup

Requires **Python 3.12+** (`requires-python = ">=3.12"`). No PyTorch or Sentence-Transformers runtime is needed.

### Windows (PowerShell)

```powershell
cd services/ai-tutor
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pip check
```

### Linux / macOS

```bash
cd services/ai-tutor
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pip check
```

---

## Environment Configuration (Dev vs Production)

Copy `.env.example` to `.env` locally (never commit `.env` or actual credentials):

```powershell
Copy-Item .env.example .env
```

Generate a 48-byte internal HMAC shared secret and configure the exact same value in both `services/ai-tutor/.env` and `apps/backend/.env.local` (or `apps/backend/.env`):

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

| Setting | Development Default | Production Requirement |
| :--- | :--- | :--- |
| `APP_ENV` | `development` | `production` |
| `ALLOW_NON_PRODUCTION_DATASETS` | `true` (via `development` default) | `false` / unset (hard error if `true`) |
| `QDRANT_MODE` | `local` (`./data/qdrant`) | `server` (`QDRANT_URL` + `QDRANT_API_KEY`) |
| `DOCUMENT_REGISTRY_PATH` | `./data/registry/documents.db` | Persistent shared DB / managed volume |
| `AI_SERVICE_SHARED_SECRET` | Local 32+ char secret | Secrets Manager secret rotated cleanly |
| `GEMINI_API_KEY` | Local API key | Secrets Manager API key |
| `LLM_PROVIDER` | `gemini` (`gemini-3.5-flash-lite`) | Explicit `gemini` or `groq` (never auto-fallback) |

---

## Running the Service & Health Checks

```powershell
cd services/ai-tutor
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Verify readiness:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/live
Invoke-RestMethod http://127.0.0.1:8000/health/ready
```

---

## Curriculum Preparation & Ingestion Commands

> **Important:** Curriculum binaries (`knowledge_base/documents/**`) and local vector/registry storage (`data/`) are excluded from Git. Production environments require `dataset_tier="production"` approved documents.

```powershell
# 1. Inspect / prepare curriculum with font/heading rules & manifest corrections
python scripts/prepare_curriculum.py --manifest knowledge_base/manifests/grade1_math_plain_manifest.json

# 2. Preview ingestion without Gemini API calls or database writes (default dry-run)
python scripts/ingest_document.py --manifest knowledge_base/manifests/grade1_math_plain_manifest.json

# 3. Execute live embedding ingestion into Qdrant + DocumentRegistry
python scripts/ingest_document.py --manifest knowledge_base/manifests/grade1_math_plain_manifest.json --execute

# 4. Safe replacement or recovery
python scripts/ingest_document.py --manifest <manifest.json> --execute --replace
python scripts/ingest_document.py --manifest <manifest.json> --execute --reconcile

# 5. Read-only inspection
python scripts/list_documents.py
python scripts/inspect_vector_store.py
```

---

## Conversation Sidebar & Memory Limitations

- **Full-Screen Temporary Sidebar (`apps/frontend/src/components/student/StickyBottomContainer.tsx`):**
  - Renders only in full-screen mode (`100vw × 100dvh`), keeping the original compact widget (`430px`) unchanged.
  - Supports **New Chat**, **Recent Chats** (live React state only — never persisted in MongoDB, `localStorage`, or `sessionStorage`), and **Collapse / Expand** controls.
  - Collapsing the sidebar or switching compact ↔ full-screen preserves visible React history; closing with **X** removes all visible history so reopening starts on a fresh welcome screen while retaining the active `conversationId` for server memory continuity.
- **Context-Aware Follow-Up Retrieval (`app/rag/conversation_query_builder.py`):**
  - Resolves topicless follow-up questions (*"Give me an example."*, *"Explain it more simply."*, *"Tell me more."*, *"Why?"*) deterministically from prior safe `user` turns without extra LLM query-rewriting calls, prioritizing new topics whenever introduced and requesting clarification (`0` embedding/LLM calls) when no reliable topic exists.
- **Three-Exchange Memory Limitation:**
  - Backend memory (`apps/backend/src/lib/ai/tutorMemory.ts`) retains at most the **last 3 completed Q&A pairs** (`6` turns, `4000` chars max, `30`-minute idle TTL, `500` bucket cap).
  - Once an earlier topic rolls out of that 3-exchange window and only topicless follow-ups remain, the tutor asks for clarification instead of guessing context or promoting previous AI replies into curriculum sources.
  - **New Chat** (`/api/student/ai-tutor/reset`), **grade changes**, and **logout** (`/api/auth/logout`) clear both visible React history and server-side memory while rejecting stale in-flight responses.

---

## Running Automated Tests

From repository root or `services/ai-tutor`:

```powershell
services/ai-tutor/.venv/Scripts/python.exe -m pytest services/ai-tutor/tests -rs -q
```
