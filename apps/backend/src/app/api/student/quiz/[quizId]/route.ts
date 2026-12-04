/**
 * GET /api/student/quiz/[quizId]
 *
 * Serves one quiz for the signed-in student's grade:
 *
 *  • practice-<lessonId> — the lesson practice quiz, as before.
 *  • test-<lessonId>     — the lesson test: fresh questions on the lesson's own
 *                          topic (src/lib/lesson-test), in the grade given by
 *                          ?grade= (the lesson screen's grade), else the
 *                          student's own.
 *  • adaptive            — a placement quiz for a new learner, otherwise
 *                          practice focused on their weakest skill.
 *  • adaptive-<skill>    — practice on one skill at the student's level.
 *
 * Options come back without their answer key — grading happens in
 * POST /api/student/quiz/submit against the server's own copy. Each serve
 * pins its question ids in a quiz session (`sessionId`), which makes the
 * submission validated and idempotent.
 */
import crypto from "crypto";
import { NextResponse } from "next/server";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { requireMembership } from "@/lib/billing/guards";
import { db } from "@/lib/db";
import { buildQuiz, questionIdsForQuiz } from "@/lib/student/practice-quiz";
import { createQuizSession } from "@/lib/adaptive/quiz-session";
import { buildAdaptiveQuiz, isAdaptiveQuizId, loadLearnerState, studentGrade } from "@/lib/adaptive/service";
import { buildLessonTest, isLessonTestQuizId, lessonIdFromTestQuizId } from "@/lib/lesson-test/lesson-test";
import { resolveLessonTestTopic } from "@/lib/student/lesson-resources";
import { UnsafePathError } from "@/lib/content/curriculum-store";
import type { AuthResponse } from "@intellia360/shared/types/auth";
import { requireLearningPath } from "@/lib/billing/guards";

type Params = { params: Promise<{ quizId: string }> };

function notFound() {
  return NextResponse.json<AuthResponse>(
    { success: false, message: "That quiz isn't available yet." },
    { status: 404 }
  );
}

export async function GET(request: Request, { params }: Params) {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;
  const needsPlan = await requireMembership(session);
  if (needsPlan) return needsPlan;

  const { quizId } = await params;
  // Practice ids embed a lesson id, which teachers enter freely on assignments,
  // so only the length is bounded; adaptive ids are validated strictly below.
  if (!quizId || quizId.length > 200) return notFound();

  try {
    if (isAdaptiveQuizId(quizId)) {
      // Smart Practice comes with a membership (Core and above).
      const locked = await requireLearningPath(session);
      if (locked) return locked;

      const state = await loadLearnerState(session.userId);
      const built = buildAdaptiveQuiz(state, quizId, crypto.randomUUID());
      if (!built) return notFound();

      // An adaptive quiz cannot be re-derived at grading time, so it is only
      // served once its session exists.
      const quizSession = await createQuizSession(db as unknown as import("@/lib/adaptive/quiz-session").SessionDb, {
        userId: session.userId,
        grade: state.grade,
        quizId,
        mode: "adaptive",
        questionIds: built.questionIds,
        focusSkill: built.plan.focusSkill,
        targetLevel: built.plan.targetLevel,
      });

      return NextResponse.json(
        {
          success: true,
          message: "OK",
          data: {
            ...built.quiz,
            mode: "adaptive",
            sessionId: quizSession.id,
            expiresAt: quizSession.expiresAt.toISOString(),
            adaptation: built.adaptation,
          },
        },
        { status: 200 }
      );
    }

    if (isLessonTestQuizId(quizId)) {
      const lessonId = lessonIdFromTestQuizId(quizId)!;
      const gradeParam = new URL(request.url).searchParams.get("grade")?.trim();
      const grade = gradeParam || (await studentGrade(session.userId)).grade;

      let topic;
      try {
        topic = await resolveLessonTestTopic(lessonId, grade);
      } catch (err) {
        if (err instanceof UnsafePathError) return notFound();
        throw err;
      }
      const built = topic ? buildLessonTest(lessonId, topic) : null;
      if (!topic || !built) return notFound();

      // Every serve writes new questions, so — like an adaptive quiz — a test
      // is only served once its session pins them for grading.
      const quizSession = await createQuizSession(db as unknown as import("@/lib/adaptive/quiz-session").SessionDb, {
        userId: session.userId,
        grade: topic.grade,
        quizId,
        mode: "test",
        questionIds: built.questionIds,
      });

      return NextResponse.json(
        {
          success: true,
          message: "OK",
          data: {
            ...built.quiz,
            mode: "test",
            sessionId: quizSession.id,
            expiresAt: quizSession.expiresAt.toISOString(),
          },
        },
        { status: 200 }
      );
    }

    // Grade drives which questions are in scope; fall back to grade1 rather than
    // serving nothing to an account whose profile has not been set up yet.
    const { grade } = await studentGrade(session.userId);
    const quiz = buildQuiz(quizId, grade);
    if (!quiz) return notFound();

    // The practice quiz is reproducible from its id, so it still works without a
    // session; a session failure therefore degrades to the original behaviour.
    let sessionId: string | null = null;
    try {
      const created = await createQuizSession(db as unknown as import("@/lib/adaptive/quiz-session").SessionDb, {
        userId: session.userId,
        grade,
        quizId,
        mode: "practice",
        questionIds: questionIdsForQuiz(quizId, grade),
      });
      sessionId = created.id;
    } catch (err) {
      console.error("[student/quiz] could not create practice session", err);
    }

    return NextResponse.json(
      { success: true, message: "OK", data: { ...quiz, mode: "practice", sessionId } },
      { status: 200 }
    );
  } catch (err) {
    console.error("[student/quiz]", err);
    return NextResponse.json<AuthResponse>(
      { success: false, message: "An unexpected error occurred" },
      { status: 500 }
    );
  }
}
