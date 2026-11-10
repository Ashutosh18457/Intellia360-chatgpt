# Release: adaptive learning + learning dashboard (AWS)

Step-by-step go-live for the `feature/adaptive-learning` branch. It ships:

- **Adaptive learning** (commit `ce25b99`): topic mastery, recommendations, adaptive quizzes, AI Tutor learner profile. See [ADAPTIVE-LEARNING.md](ADAPTIVE-LEARNING.md).
- **Learning dashboard**: `/student/adaptive-learning` (sidebar: *Learning Path*) and `GET /api/student/adaptive-learning/progress`. See §12 of the same doc.

Allow about 45 minutes. You need **write access to the GitHub repo** and **AWS console access with Session Manager** on the API instance. First-time AWS setup is in [DEPLOYMENT-AWS.md](DEPLOYMENT-AWS.md); this assumes it is done and earlier deploys have worked.

## What changes on AWS

| Part | How it changes | Manual? |
|---|---|---|
| API on EC2 (`apps/backend`) | `Backend — build & deploy to EC2` workflow, on merge to `main` | No |
| Website on S3 + CloudFront (`apps/frontend`) | `Frontend — build & deploy to S3 + CloudFront` workflow, on merge to `main` | No |
| MongoDB | Two **new** collections: `skill_mastery`, `quiz_sessions`, plus their indexes. Nothing existing changes | **Yes**: step 5 |
| Environment variables | None required. Optional: `GROQ_TIMEOUT_MS` (AI Tutor timeout, default `20000`) in `/srv/intellia360/shared/.env` | No |
| CloudFront router, Nginx, IAM, GitHub variables | No change | No |
| Nightly DB maintenance | Starts pruning abandoned quiz sessions automatically (inside the `Database backup` workflow) | No |

---

## Before release day

### A. Check the curriculum editor issue (5 minutes)

Every backend deploy runs `db:restore-curriculum`, which copies curriculum editor saves back onto the new server release. A known bug makes it skip files whose **first** editor save created them. After a deploy those edits vanish from the site; they are still in the database.

On the API instance (Session Manager, see step 5 for how to open a shell):

```bash
sudo -iu intellia
cd /srv/intellia360/current
npm run db:restore-curriculum -- --dry-run
npm run db:restore-curriculum -- --dry-run --include-deleted
```

Each run ends with `… N mirrored total.` Work out:

> second run's total − first run's total − number of lines marked `(was deleted)` in the second run

- **0:** you are not affected. Carry on.
- **More than 0:** that many editor files would be dropped by the deploy. Get the one-line fix into the branch before you merge: the script should use the same `notDeleted()` filter as `src/lib/db-filters.ts`.

Compare the totals, not the file lists: files already identical on disk are skipped without being listed.

### B. Confirm the GitHub configuration still exists

Settings → Secrets and variables → Actions:

- secret `AWS_DEPLOY_ROLE_ARN`
- variables `AWS_REGION`, `EC2_INSTANCE_ID`, `FRONTEND_S3_BUCKET`, `FRONTEND_CLOUDFRONT_DISTRIBUTION_ID`, `NEXT_PUBLIC_API_URL`

If previous deploys worked, these are already set.

---

## Release steps

### 1. Open the pull request

https://github.com/Intellia-SG/intellia360-final/compare/main...feature/adaptive-learning

Create the PR into `main` and wait for every check to pass: backend typecheck and build, frontend typecheck, static build and route check.

CI does not run the unit tests, so also run them on your machine:

```bash
npm ci
npm test          # 200 tests, all must pass
```

### 2. Back up the database

GitHub → **Actions → Database backup → Run workflow**. Reason: `before adaptive learning release`. Wait until it succeeds.

### 3. Merge the pull request

Both deploy workflows start immediately. Watch them under **Actions**.

- The **frontend** usually finishes first (about 5 minutes). Until the backend is done, the new dashboard shows "couldn't be loaded" and adaptive quizzes say "not available". This is expected.
- The **backend** builds on the instance (about 10–15 minutes), then switches over. It checks `/api/health` and rolls itself back if the new release doesn't answer.

Note the merge commit's SHA. You need it to roll back.

### 4. Wait for the backend deploy to go green

Don't start step 5 before it finishes: the server needs the new code to know about the new collections.

If it fails, the log is in the Actions run and in CloudWatch → Log groups → `/intellia360/deploy`. The site keeps running the previous release.

### 5. Create the new collections (do this straight away)

AWS console → **Systems Manager → Session Manager → Start session** → the API instance:

```bash
sudo -iu intellia
cd /srv/intellia360/current/apps/backend

# 1. Preview. Read-only, changes nothing.
npx prisma migrate diff --from-schema-datasource prisma/schema.prisma --to-schema-datamodel prisma/schema.prisma
```

Read the preview:

- **Only `[+]` lines** (additions such as the `skill_mastery` and `quiz_sessions` collections and their indexes): go on.
- **Any `[-]` or `[*]` line:** stop. The live database differs from the schema and `db push` would change existing indexes. Don't continue; investigate first.

```bash
# 2. Apply.
npx prisma db push
```

Never add `--force-reset` or `--accept-data-loss`.

Why straight away: the unique index on `skill_mastery` is what stops the same student's topic being saved twice when two quizzes finish at the same moment. Until it exists that protection is missing.

### 6. Check it is live

From any terminal:

```bash
curl https://api.yourdomain.com/api/health
# → 200

curl -i https://api.yourdomain.com/api/student/adaptive-learning/progress
# → 401 (signed out). A 404 means the new backend is not live.
```

In a browser, signed in as a **test student**:

1. The sidebar has **Learning Path**. It opens a page saying "Let's find your starting point".
2. **Start placement quiz**: five questions, header *Placement quiz*. Submit.
3. The result shows each answer, topic mastery and a **See all your progress →** link.
4. On the dashboard you see an overall score, a bar on today in *Practice activity*, the quiz under *Recent quizzes*, and a *Your next smart quiz* card.
5. Press back and submit the same quiz again. No extra XP is given.

Done. Tell the team the release is out.

---

## If something goes wrong

| What you see | What to do |
|---|---|
| Dashboard says "couldn't be loaded" well after both deploys finished | Check that the backend deploy succeeded. Run the `curl … /progress` check: 404 means the old API is still live, so re-run the backend workflow (Actions → Run workflow on `main`). |
| Quizzes or the dashboard error after step 5 was skipped | Do step 5. |
| `db push` fails with a duplicate-key error | Stop. Two quizzes created the same topic record before the index existed. Remove the duplicate `skill_mastery` row (same `userId`, `grade`, `skill`; keep the one with the higher `attempts`), then run `db push` again. |
| AI Tutor answers "busy" / slow | Groq rate limit or timeout. Optionally raise `GROQ_TIMEOUT_MS` in `shared/.env` and restart: `pm2 restart intellia360-api`. |

## Rollback

**Everything (website and API):** revert the merge on `main`. Both workflows redeploy the previous version.

```bash
git checkout main && git pull
git revert -m 1 <merge-commit-sha>
git push
```

If the PR was squash-merged, use `git revert <squash-commit-sha>` instead.

**API only, fastest** (Session Manager):

```bash
sudo -iu intellia
cd /srv/intellia360
git -C repo.git fetch -q origin '+refs/heads/*:refs/heads/*'
git -C repo.git show 2f84f83:deploy/deploy.sh | bash -s -- 2f84f83
```

`2f84f83` is the `main` commit live before this release. The new collections can stay; the old code ignores them.

## After the release

- **About a day later**, once every browser has loaded the new website, make `sessionId` required in `apps/backend/src/app/api/student/quiz/submit/route.ts`. This closes the old gap where a practice quiz could be submitted again for more XP. Ship it as a normal change through a PR.
- The *Mastery over time* chart can only show about the last 20 answers per topic (2–3 weeks for an active student). Storing a daily snapshot would show longer history; that needs a small new collection and is not part of this release.
