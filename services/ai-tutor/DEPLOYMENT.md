# Intellia AI Tutor — Deployment Guide (Development vs Production / AWS)

## 1. Local Development vs Production Configuration Matrix

| Area | Local Development | Production / AWS Target |
| :--- | :--- | :--- |
| **Python Environment (`APP_ENV`)** | `development` | `production` |
| **Dataset Policy** | `development` / `test` datasets allowed (`ALLOW_NON_PRODUCTION_DATASETS` defaults true in dev) | **Fail-closed:** Only `production` tier verified documents allowed (`APP_ENV=production` rejects non-prod flags) |
| **Qdrant Storage (`QDRANT_MODE`)** | `local` (`./data/qdrant`, single-process file lock) | `server` (`QDRANT_URL`, `QDRANT_API_KEY`, managed Qdrant Cloud / ECS Qdrant container) |
| **Document Registry** | Local SQLite (`./data/registry/documents.db`) | Shared persistent database or durable single-writer service storage |
| **LLM & Embedding Keys** | `.env` gitignored locally | AWS Secrets Manager / SSM Parameter Store injected at runtime |
| **HMAC Internal Secret** | `AI_SERVICE_SHARED_SECRET` matching across `apps/backend` and `services/ai-tutor` | Managed rotated secret (>= 32 random chars) shared between Next.js backend and internal Python service; use `AI_SERVICE_SHARED_SECRET_PREVIOUS` for zero-downtime rollover |
| **Tutor Conversation Memory** | Process-local bounded Map (`500` buckets, `30m` TTL) | Shared **Redis / ElastiCache** or TTL-indexed DB store across ECS/EC2 backend tasks |

---

## 2. Running Locally Alongside Website

1. **Start Python AI Tutor (`http://127.0.0.1:8000`):**
   ```powershell
   cd services/ai-tutor
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
   > **Windows Single-Process Lock Note:** In `QDRANT_MODE=local`, only one Python process can open `./data/qdrant` at a time. Stop the FastAPI server before running CLI write/inspection scripts (`ingest_document.py`, `inspect_vector_store.py`).

2. **Start Website Backend (`http://localhost:4000`) & Frontend (`http://localhost:3000`):**
   ```powershell
   npm run dev
   ```

3. **Production Verification Builds:**
   > **Windows Prisma Lock Note:** Stop running Next.js backend dev processes before running `npm run build:backend` so `prisma generate` can replace `query_engine-windows.dll.node` without `EPERM`.
   ```powershell
   npm run build:backend
   npm run build:frontend
   ```

---

## 3. AWS Multi-Instance Production Requirements

When deploying behind an AWS Application Load Balancer with multiple backend and AI Tutor replicas:

1. **Qdrant Server Mode:** Run Qdrant as a persistent networked service (`QDRANT_MODE=server`) via `docker-compose.yml` or Qdrant Cloud on an encrypted volume, configuring `QDRANT_URL` and `QDRANT_API_KEY`. Local file-based Qdrant cannot be shared across containers.
2. **Distributed Conversation Memory Store:** `apps/backend/src/lib/ai/tutorMemory.ts` uses in-process memory. Before scaling `apps/backend` horizontally beyond 1 instance without sticky sessions, implement a shared Redis/ElastiCache or MongoDB TTL adapter keeping the `(userId, verifiedGrade, conversationId)` isolation and monotonic `epoch`/`seq` guards intact.
3. **Production Curriculum Approval & Threshold Calibration:**
   - Re-ingest production-approved curriculum datasets tagged `--dataset-tier production` into Qdrant (`intellia_kb_grade1..12`) and register them cleanly.
   - Calibrate `RETRIEVAL_MIN_SCORE` (`0.65` provisional default) across Grades 1–12 using held-out evaluation sets before live traffic.
4. **Network & Secret Isolation:**
   - Keep `services/ai-tutor` on a private subnet / internal security group accessible only from the Next.js backend (`AI_TUTOR_SERVICE_URL`), never exposed directly to browsers.
   - Never prefix internal credentials (`AI_SERVICE_SHARED_SECRET`, `GEMINI_API_KEY`, `GROQ_API_KEY`) with `NEXT_PUBLIC_`.
5. **Groq Provider Readiness (Optional):**
   - Gemini (`gemini-embedding-001` + `gemini-3.5-flash-lite`) is verified live. If enabling Groq (`LLM_PROVIDER=groq`), supply `GROQ_API_KEY` and run `python scripts/inspect_llm.py --verify-active` and live evaluation first.
