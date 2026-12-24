/**
 * POST /api/student/quiz/submit
 *
 * Grades a quiz and records the attempt.
 *
 * With `sessionId` (every quiz served by GET /api/student/quiz/[quizId] now has
 * one): the submission is graded against the question ids pinned when the quiz
 * was served, answers are validated against them, skill mastery is updated, and
 * the session can only be submitted once — a retry returns the stored result
 * without a second XP award. See src/lib/adaptive/quiz-session.ts.
 *
 * Without `sessionId` (clients built before sessions existed): the original
 * behaviour — the question set is re-derived from the quiz id and the
 * student's grade. This path never updates mastery, because it cannot tell a
 * retry from a new attempt. Adaptive quizzes and lesson tests always require
 * a session.
 *
 * `lessonId` in the request body is accepted for the client's convenience but
 * never trusted — it is recomputed here.
 */
import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { requireMembership } from "@/lib/billing/guards";
import { db } from "@/lib/db";
import { billingDb } from "@/lib/billing/deps";
import { gradeQuiz, xpForScore } from "@/lib/student/practice-quiz";
import { submitQuizSession } from "@/lib/adaptive/quiz-session";
import { getAdaptiveOverview, isAdaptiveQuizId } from "@/lib/adaptive/service";
import { isLessonTestQuizId } from "@/lib/lesson-test/lesson-test";
import type { AuthResponse } from "@intellia360/shared/types/auth";
import type { QuizSubmitResult } from "@intellia360/shared/types/api/adaptive-learning";

const SubmitSchema = z.object({
  quizId: z.string().trim().min(1).max(200),
  sessionId: z.string().trim().min(1).max(64).optional(),
  lessonId: z.string().trim().max(200).optional(),
  answers: z
    .record(z.string().max(100), z.string().max(100))
    .default({})
    .refine((a) => Object.keys(a).length <= 50, "Too many answers"),
});

function fail(status: number, message: string) {
  return NextResponse.json<AuthResponse>({ success: false, message }, { status });
}

export async function POST(request: NextRequest) {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;
  const needsPlan = await requireMembership(session);
  if (needsPlan) return needsPlan;

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return fail(400, "Invalid request body");
  }

  const parsed = SubmitSchema.safeParse(body);
  if (!parsed.success) {
    return fail(400, parsed.error.issues[0]?.message ?? "Invalid submission");
  }

  const { quizId, sessionId, answers } = parsed.data;

  try {
    if (sessionId) {
      const outcome = await submitQuizSession(db as unknown as import("@/lib/adaptive/quiz-session").SessionDb, { userId: session.userId, sessionId, quizId, answers });
      if (!outcome.ok) return fail(outcome.error.status, outcome.error.message);

      // What to do next, from the updated profile. Best-effort: the graded
      // result stands even if this read fails.
      let nextStep: QuizSubmitResult["nextStep"] = null;
      try {
        nextStep = (await getAdaptiveOverview(session.userId)).recommendations[0] ?? null;
      } catch (err) {
        console.error("[student/quiz/submit] next step unavailable", err);
      }

      return NextResponse.json(
        {
          success: true,
          message: outcome.result.alreadySubmitted ? "Quiz already submitted" : "Quiz submitted",
          data: { ...outcome.result, nextStep },
        },
        { status: outcome.result.alreadySubmitted ? 200 : 201 }
      );
    }

    if (isAdaptiveQuizId(quizId) || isLessonTestQuizId(quizId)) {
      return fail(400, "This quiz needs a session. Please reload the quiz and try again.");
    }

    // ── Legacy path (no session) — unchanged behaviour ─────────────────────────
    const profile = await db.studentProfile.findUnique({
      where: { userId: session.userId },
      select: { id: true, grade: true, xpPoints: true },
    });

    const grade = profile?.grade ?? "grade1";
    const result = gradeQuiz(quizId, grade, answers);
    if (!result) return fail(404, "That quiz isn't available yet.");

    const xpEarned = xpForScore(result.scorePercent);

    // The attempt is the record of record; the XP top-up is best-effort so a
    // profile that does not exist yet cannot fail an otherwise valid submission.
    await db.quizAttempt.create({
      data: {
        userId: session.userId,
        lessonId: result.lessonId,
        quizId: result.quizId,
        scorePercent: result.scorePercent,
      },
    });

    if (profile) {
      await db.studentProfile.update({
        where: { id: profile.id },
        data: { xpPoints: { increment: xpEarned }, lastActiveDate: new Date() },
      });
    }

    return NextResponse.json(
      {
        success: true,
        message: "Quiz submitted",
        data: {
          quizId: result.quizId,
          lessonId: result.lessonId,
          scorePercent: result.scorePercent,
          correctAnswers: result.correctAnswers,
          totalQuestions: result.totalQuestions,
          xpEarned,
        },
      },
      { status: 201 }
    );
  } catch (err) {
    console.error("[student/quiz/submit]", err);
    return fail(500, "An unexpected error occurred");
  }
}
