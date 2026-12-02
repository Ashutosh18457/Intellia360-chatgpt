# Adaptive Learning

Tracks each student's understanding per topic from their graded quiz answers,
recommends what to do next (with the reason), pitches practice quizzes at the
right difficulty, and gives the AI Tutor a factual learner profile.

All decisions are deterministic code in `apps/backend/src/lib/adaptive/`. The
LLM only reads a summary; it never changes mastery, XP or progress.

---

## 1. Concepts

| Term | Meaning |
|---|---|
| **Skill** | A question-bank `topic` tag (`fractions`, `place-value`, …), scoped to the student's grade. Shown to students as a "topic". |
| **Lesson** | A curriculum topic in `data/grades/<grade>/curriculum.json`. |
| **Evidence** | One graded answer: question id, correct?, difficulty, time, source. |
| **Mastery** | 0–100 estimate per skill, recomputed from evidence on every read. |

Skills are linked to lessons by an explicit `skills` field on a curriculum topic
or, if absent, by the keyword map in `lib/adaptive/skill-map.ts` (reported as
`skillSource: "derived"`).

## 2. What counts as evidence

Only server-graded submissions that cannot be double-counted:

| Source | Counted | Why |
|---|---|---|
| Quiz sessions — `practice-*`, `adaptive`, `adaptive-<skill>` | ✅ | Questions pinned at serve time; one submission per session. |
| Daily quiz | ✅ | Unique per user per day; only the request that saved the attempt records it. |
| Practice quiz submitted **without** `sessionId` (old clients) | ❌ | Retries can't be told apart from new attempts. |
| `POST /api/student/quiz-attempts` | ❌ | The client reports its own score. |
| Lesson completion | ❌ for mastery | Completion is not understanding. It drives curriculum progression only. |

## 3. Mastery score

Implemented in `lib/adaptive/mastery.ts`; every constant is in `lib/adaptive/config.ts`.

1. **Recent accuracy R**: the last 20 answers, recency-weighted (weight halves
   every 6 answers). A correct *hard* answer and a missed *easy* answer count
   more than their opposites (×1.25 / ×0.8). Re-answering a question already
   answered correctly in the window counts ×0.5, so memorising cannot inflate
   the score.
2. **Historical accuracy H**: lifetime correct ÷ attempts.
3. `base = 0.7·R + 0.3·H`
4. **Consistency C**: once there are 10+ answers, `1 − stddev(accuracy per block of 5) / 0.5`.
   `raw = 100 · base · (1 − 0.15 · (1 − C))`
5. **Shrinkage** toward 50 while evidence is thin:
   `score = (n·raw + 6·50) / (n + 6)`, where n is lifetime attempts.
   A single perfect 5-question quiz scores **73**, never "proficient".
6. Fewer than **3** answers means no score (`insufficient-data`).

**Confidence** = `n / (n + 6)`: low below 0.5, high from 0.75.
**Trend** compares the last 5 answers with the 5 before them (±20 points).
**Repeated mistake**: the same question missed twice in the window.
**Recent struggle**: 3 of the last 5 answers wrong.

### Bands (initial policy, configurable)

| Score | Band | Response |
|---|---|---|
| 0–39 | Needs foundational support | Foundation lesson (prerequisites first) + easy practice with hints |
| 40–69 | Developing understanding | Targeted practice at the student's level |
| 70–84 | Nearly proficient | Targeted practice; revision after 7 idle days |
| 85–100 | Proficient | Challenge questions; revision after 14 idle days |

### Difficulty staircase

Each skill stores `difficultyLevel` (1 = easy … 3 = hard, starting at 1.75).
After each graded submission it moves toward the band's target
(1 / 1.5 / 2.25 / 2.75). It rises by at most **0.5** per submission and falls by
up to **1**. Recent struggle always steps down at least 0.5.

## 4. Recommendations

`lib/adaptive/recommendations.ts`, in priority order:

| Type | When | Action |
|---|---|---|
| `diagnostic` | Fewer than 5 graded answers in total | Placement quiz `/student/quiz/adaptive` |
| `remedial` | Band foundational, recent struggle, or repeated mistakes | Earliest teaching lesson for the skill (or its first incomplete prerequisite) + `/student/quiz/adaptive-<skill>` |
| `next-lesson` | Earliest incomplete lesson whose prerequisites are complete | `/student/lesson/<id>` |
| `targeted-practice` | Developing / nearly proficient | `/student/quiz/adaptive-<skill>` |
| `revision` | Proficient or nearly proficient and idle past the interval | `/student/quiz/adaptive-<skill>` |
| `challenge` | Proficient (one at a time) | `/student/quiz/adaptive-<skill>` |

**Guarantees**, each covered by tests:
- Lessons always come from the grade's curriculum.
- Practice is only offered for skills that exist in the grade's question pool.
- A lesson is never recommended before its prerequisites are complete.

**Prerequisites** are an explicit `prerequisites` array on a topic, or else the
previous topic in the same chapter. No curriculum declares them today.

## 5. Adaptive quizzes

`GET /api/student/quiz/adaptive` gives a placement quiz to new learners
(difficulty spread easy → hard). Otherwise it serves 3 questions on the
most-needed skill and 2 on the next ones. `adaptive-<skill>` serves 5 on that
skill at its stored level.

Selection (`lib/adaptive/quiz-selection.ts`) prefers, in order:
1. The requested skill, within one difficulty level of the target.
2. The closest difficulty.
3. Questions not answered recently.

When the bank cannot honour the plan, the response says so
(`adaptation.limitedByBank`) and the UI shows it.

Difficulty adapts **between quizzes**: questions in one quiz are served together,
as the existing quiz screen expects.

### Sessions and idempotency (`lib/adaptive/quiz-session.ts`)

Every served quiz, practice ones included, creates a `QuizSession` holding its
question ids. `POST /api/student/quiz/submit` with `sessionId`:

1. Loads the session for the signed-in student only. Anyone else's gets a 404.
2. Replays the stored result if it was already submitted, with `alreadySubmitted: true` and no new XP.
3. Rejects:
   - expired sessions (410, after 6 h)
   - answers to questions it didn't serve (400)
   - unknown option ids (400)
4. In **one transaction**:
   - Claims the session with a conditional `OPEN → SUBMITTED` update, so only
     one concurrent request wins.
   - Writes the `QuizAttempt`.
   - Adds XP (unchanged formula, max 50).
   - Stores the result.
5. **Then, separately**, updates mastery (version guard, retried on write
   conflict). Only the request that won the claim gets here, so evidence lands at
   most once. A failure is logged and skipped: it can never fail the submission,
   its XP or its attempt. The daily quiz records mastery the same way, after its
   own unchanged transaction commits.

XP, gems, badges and the daily-quiz rewards are unchanged.

## 6. AI Tutor

`POST /api/student/ai-tutor` now:
- Validates its body: message ≤ 1000 chars, history ≤ 50 entries.
- Builds a learner profile on the server (`lib/adaptive/tutor-context.ts`) from:
  - the curriculum lesson (title, notes, prerequisite status)
  - mastery for the lesson's skills
  - up to 3 recently missed questions, with answer and explanation
  - recommended difficulty
  - the next objective
  - a teaching approach chosen by band
- Uses the curriculum's lesson title over the one the browser sends.
- Instructs the model to give hints before answers, and to treat chat practice
  questions as unscored.
- Times out Groq after `GROQ_TIMEOUT_MS` (default 20000), and maps rate limits
  to 429 and upstream failures to 503 with a friendly message.
- Still answers if the profile can't be built.

Client fix: the tutor used to send `grade: "grade1"` for everyone, so students
above grade 1 were told their grade was locked. It now sends the profile grade.

## 7. Teacher view

`GET /api/teacher/classes/<classId>/mastery` returns per-student summaries and
per-skill class averages, **only for classes the caller owns**. Any other class
id (even one that exists) is a 404. No answer-level data or emails are returned.
The teacher UI still runs on mock data, so nothing renders this yet.

---

## 8. Database changes and safe setup

Two **new** collections. No existing collection or field changes:

| Model / collection | Purpose | Indexes |
|---|---|---|
| `SkillMastery` / `skill_mastery` | Evidence window, lifetime counters, difficulty level, version | unique `(userId, grade, skill)`; `(userId, grade)` |
| `QuizSession` / `quiz_sessions` | Served question ids, status, stored result | `(userId, createdAt)`; `(status, expiresAt)` |

`User` gains back-relations only (no stored field).

**Apply on the API server (MongoDB uses `db push`, never `prisma migrate`).** On
EC2, `apps/backend/.env` is already linked to `shared/.env`, so `DATABASE_URL` is
set. Open a Session Manager shell right after the backend deploy:

```bash
cd /srv/intellia360/current
npm run db:backup      # 1. archive first
cd apps/backend
npx prisma migrate diff --from-schema-datasource prisma/schema.prisma --to-schema-datamodel prisma/schema.prisma
                       # 2. read-only preview of what db push would change
cd ../..
npm run db:indexes     # 3. prisma db push: creates the two collections + indexes
```

The preview (step 2) must list only additions (`[+]`): the `skill_mastery` and
`quiz_sessions` collections and their four indexes. If it shows any `[-]` or
`[*]` line, the live database has drifted from the schema, and `db push` would
change existing indexes. Stop and investigate before step 3.

Run it promptly after the deploy. The indexes, including the unique one that
backs the concurrent-write protection, exist only once step 2 has run.

**From a workstation instead:** these scripts read `DATABASE_URL` from the
environment or from `apps/backend/.env` (gitignored). In Windows PowerShell,
which has no `&&`, set it for the current window only and run each command on
its own line:

```powershell
$env:DATABASE_URL = '<connection string>'
npm run db:backup
cd apps\backend
npx prisma migrate diff --from-schema-datasource prisma/schema.prisma --to-schema-datamodel prisma/schema.prisma
npx prisma db push
```

Use **single quotes**: inside double quotes PowerShell expands `$` and backticks,
which silently corrupts a password that contains them. Special characters in the
password (`@ : / ? # [ ] %`) must also be URL-encoded. The database must accept
connections from that machine (e.g. the Atlas IP access list).

Run the preview first and push only if it lists additions alone. **Do not** pass
`--force-reset` or `--accept-data-loss` to `db push`.
The backup script reads models from the schema, so both collections are backed
up automatically.

**Rollout order:**
1. Backend first. It is backward compatible: today's frontend keeps working
   through the legacy submit path.
2. Then the frontend.
3. Once every client sends `sessionId`, make it required in
   `app/api/student/quiz/submit/route.ts`. The legacy path is the only remaining
   way to re-POST a practice quiz for repeat XP (a pre-existing gap).

`scripts/db-maintenance.mjs` now prunes never-submitted sessions that expired
more than `QUIZ_SESSION_RETENTION_DAYS` (default 7) ago. Submitted sessions are
kept as learner records.

---

## 9. API reference

All student endpoints use the existing session cookie, return
`{ success, message, data }`, take **no student id or grade parameter** (the
profile grade is used) and send `Cache-Control: no-store`.

| Endpoint | Purpose | Errors |
|---|---|---|
| `GET /api/student/adaptive-learning` | Overview: summary, skills, strengths, needs-work, recommendations, band policy | 401, 403, 500 |
| `GET /api/student/adaptive-learning/mastery?skill=<id>` | Skill mastery; `skill` optional | 400 malformed, 404 not in grade |
| `GET /api/student/adaptive-learning/recommendations?limit=1..20` | Recommendations only | 400 bad limit |
| `GET /api/student/adaptive-learning/progress?days=7..90` | Progress over time (default 30 days); see §12 | 400 bad days |
| `GET /api/student/quiz/<quizId>` | Now also `adaptive`, `adaptive-<skill>`; adds `sessionId`, `mode`, `hint`, `difficulty`, `adaptation` | 404 |
| `POST /api/student/quiz/submit` | Accepts `sessionId`; adds `review`, `mastery`, `nextStep`, `alreadySubmitted` | 400, 404, 409, 410 |
| `GET /api/teacher/classes/<classId>/mastery` | Class mastery (owner only) | 401, 403, 404 |

There is no separate `/assess` endpoint. Assessment goes through the existing
quiz submission, so scoring logic is not duplicated.

**Overview (abridged):**

```json
{
  "success": true,
  "data": {
    "grade": "grade3",
    "status": "ready",
    "summary": { "overallMastery": 56, "assessedSkills": 2, "totalSkills": 11,
                 "totalResponses": 17, "streakDays": 3,
                 "lessons": { "available": true, "total": 55, "completed": 1 } },
    "skills": [{ "skill": "fractions", "label": "Fractions", "score": 37,
                 "band": "foundational", "confidence": 54, "confidenceLabel": "medium",
                 "evidenceCount": 7, "correctCount": 2, "trend": "declining",
                 "recommendedDifficulty": "easy", "questionsAvailable": 2,
                 "practiceHref": "/student/quiz/adaptive-fractions" }],
    "recommendations": [{
      "id": "remedial:fractions", "type": "remedial", "title": "Strengthen fractions",
      "reason": "You answered 2 of your last 7 fractions questions correctly (mastery 37%, needs foundational support). Several of your most recent answers were incorrect. \"Meaning of fractions\" teaches the basics. Then practise with easier questions and hints.",
      "lesson": { "id": "meaning-of-fractions", "title": "Meaning of fractions" },
      "actions": [
        { "label": "Start Meaning of fractions", "href": "/student/lesson/meaning-of-fractions", "kind": "lesson" },
        { "label": "Practise with easier questions", "href": "/student/quiz/adaptive-fractions", "kind": "quiz" }
      ]
    }]
  }
}
```

**Serve `adaptive-fractions` (grade 3), adaptation block:**

```json
{ "sessionId": "09125f58-…", "mode": "adaptive",
  "adaptation": { "kind": "skill", "focusSkill": "fractions", "targetDifficulty": "easy",
    "reason": "Your fractions mastery is 37% (needs foundational support), so questions are pitched at easy level.",
    "matchedSkill": 2, "matchedDifficulty": 3, "limitedByBank": true } }
```

**Submit:**

```json
// request
{ "quizId": "adaptive-fractions", "sessionId": "09125f58-…", "answers": { "dq_g3_003": "b", "…": "…" } }
// response (201; a retry returns the same body with "alreadySubmitted": true and 200)
{ "scorePercent": 60, "correctAnswers": 3, "totalQuestions": 5, "xpEarned": 30,
  "review": [{ "questionId": "dq_all_006", "isCorrect": false, "correctOptionId": "a",
               "explanation": "847 → the tens digit is 4 (less than 5), so round down to 800." }],
  "mastery": [{ "skill": "fractions", "before": 37, "after": 49, "band": "developing" }],
  "alreadySubmitted": false,
  "nextStep": { "type": "remedial", "title": "Strengthen fractions", "…": "…" } }
```

Practice-quiz reviews return only `isCorrect` per question. Those quizzes serve
the same questions on every retry, so revealing answers would let a student
farm a perfect score.

---

## 10. Testing

```bash
npm test                 # Vitest, apps/backend — 200 tests
```

The suites cover:
- mastery maths and band boundaries
- insufficient data
- correct, incorrect and partial submissions
- the difficulty staircase and question selection
- recommendations and prerequisite enforcement
- curriculum graph building, including the real grade 1–5 curricula
- session idempotency, including concurrent duplicates and version-conflict retry
- answer and question-id validation
- route authentication, roles and per-student data isolation
- teacher class ownership
- Groq timeout, rate-limit, upstream and empty-reply handling
- the tutor never writing records

The DB-facing code runs against an in-memory fake (`lib/adaptive/test-support/fake-db.ts`)
that serialises transactions and rolls them back on error.

**Manual end-to-end check** (local MongoDB replica set, after `db push`):
1. Sign in as a fresh grade-3 student. The dashboard's *Your Learning Path*
   shows "Let's find your starting point" with a placement-quiz recommendation.
2. Take `/student/quiz/adaptive`. The header says *Placement quiz*. Submit.
   The result shows a per-question review, topic mastery changes and a next
   step.
3. Press back and resubmit (or replay the POST). The response is
   `alreadySubmitted: true` and XP is unchanged.
4. Take the daily quiz. Its answers appear in the topic mastery counts.
5. Answer a skill's questions wrongly a few times. A *Needs support*
   recommendation names a real grade-3 lesson and an easier practice quiz.
6. Open the AI Tutor on that lesson and ask for help. The answer starts with a
   hint rather than the solution.

---

## 11. Limitations and content needed

- **The question bank is the main constraint.** 50 questions in total:
  - Grades 1–5 have 1–4 questions per skill.
  - Grade 5 has no *easy* grade-specific questions.
  - Grades 6–12 have only the 8 cross-grade questions, and grades 6, 8, 9, 11
    and 12 have no curriculum chapters.

  Full difficulty adaptation needs roughly **≥ 3 questions per skill per
  difficulty per grade**. Until then quizzes report `limitedByBank`.
- **Coarse tags**: `logic` is a catch-all for word problems, so it is practised
  but never linked to a lesson.
- **Curriculum metadata.** To replace the heuristics, add to topics in
  `curriculum.json`:

  ```json
  { "id": "equivalent-fractions", "title": "Equivalent fractions",
    "skills": ["fractions"], "prerequisites": ["meaning-of-fractions"] }
  ```

  Unknown prerequisite ids are ignored and reported, never enforced.
- **Not tracked:** time on task and hint use (neither exists server-side today).
  Mastery is per grade; switching grade starts a fresh profile.
- **Retake economics are unchanged:** every newly served quiz can earn XP, as
  before.
- The teacher endpoint exists, but the teacher UI is still mock-data based.

---

## 12. Learning dashboard (student)

`/student/adaptive-learning` (sidebar: **Learning Path**; also linked from the
dashboard panel and the quiz result screen). Code:
`apps/frontend/src/components/student/adaptive/`.

| Section | Source |
|---|---|
| Overall mastery, topic counts, streak, revision due | Overview |
| Topics that need attention (weakest first, with reasons and the next difficulty) | Overview `skills` |
| Your next smart quiz (focus topic, question mix, level) | Progress `nextQuiz` |
| Strengths, time to revise, recommended next steps | Overview |
| Mastery over time, practice activity (7 / 30 / 90 days, each with a table view) | Progress |
| Recent quizzes with the mastery change each caused | Progress `quizzes` |
| Learn from your mistakes (hint, then answer) | Progress `mistakes` |
| All topics: mastery line, latest answers, difficulty staircase | Overview + Progress `skills` |

### How progress is computed (`lib/adaptive/progress.ts`)

Nothing new is stored; it is all derived from existing records:

- **Mastery over time.** For each day, answers given after that day are
  removed from each topic's stored window and lifetime counters, and the same
  `computeMastery` runs on the rest. Today's point therefore always equals the
  overview's `overallMastery` (same `overallMastery()` helper).
- **History limit.** A topic keeps only its last 20 answers. Once older ones
  have been dropped, earlier mastery can't be rebuilt, so days before
  `historyFrom` are `null` and the chart says where history starts. For an
  active student that can be as little as 2–3 weeks. A daily snapshot
  collection would lift this limit.
- **Activity and quiz history** come from submitted `QuizSession`s and
  `DailyQuizAttempt`s for the profile grade: the same server-graded sources as
  mastery. Days are UTC, like the daily quiz and streak.
- **Mistakes to review**: questions missed in an adaptive or daily quiz and not
  answered correctly since. Those quizzes already reveal answers on
  submission; practice-quiz misses are never shown, so practice answers stay
  hidden.
- **Next quiz** is `planAutoQuiz`, the planner `/student/quiz/adaptive` itself
  uses. The served quiz can still differ when the bank is short of questions.
