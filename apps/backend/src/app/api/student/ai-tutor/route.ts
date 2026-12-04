import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { z } from "zod";
import { requireStudentSession } from "@/lib/student/require-student-session";
import type { AuthResponse } from "@intellia360/shared/types/auth";
import type { AiTutorResponse } from "@intellia360/shared/types/api/aiTutor";
import { getTutorResponse, GroqError } from "@/lib/ai/groqProvider";
import { loadLearnerState, studentGrade } from "@/lib/adaptive/service";
import { buildTutorContext } from "@/lib/adaptive/tutor-context";
import { billingDb } from "@/lib/billing/deps";
import { accessFor } from "@/lib/billing/guards";
import { AI_TUTOR_FEATURE, consumeAllowance, dayKey, releaseAllowance } from "@/lib/billing/quota";

/**
 * POST /api/student/ai-tutor
 *
 * Secure AI Tutor endpoint.
 *
 * Flow:
 * 1. Authenticate student
 * 2. Validate the request body
 * 3. Get student's actual grade from database and enforce it
 * 4. Build the learner profile from the student's own data (deterministic)
 * 5. Send lesson + profile + conversation to Groq
 * 6. Return AI response
 *
 * The model only reads the learner profile. Nothing here lets it change
 * mastery, XP or progress — those move only through graded quiz submissions.
 */

// Optional fields accept null as "not sent", as the route always has.
const TutorRequestSchema = z.object({
  message: z.string().max(1000, "Please keep your question under 1000 characters.").nullish(),
  grade: z.string().max(20).nullish(),
  lessonId: z.string().max(200).nullish(),
  lessonTitle: z.string().max(200).nullish(),
  topic: z.string().max(200).nullish(),
  conversationHistory: z
    .array(z.object({ sender: z.enum(["bot", "user"]), text: z.string().max(4000) }))
    .max(50)
    .nullish(),
});

/** Client-supplied labels are only a fallback; keep them to one short line. */
function clientLabel(value: string | undefined): string {
  return (value ?? "").replace(/\s+/g, " ").trim().slice(0, 120);
}

export async function POST(request: NextRequest) {
  // --------------------------------------------------
  // 1. Authenticate student
  // --------------------------------------------------

  const { session, errorResponse } =
    await requireStudentSession();

  if (errorResponse) {
    return errorResponse;
  }

  // --------------------------------------------------
  // 2. Parse and validate request body
  // --------------------------------------------------

  let raw: unknown;

  try {
    raw = await request.json();
  } catch {
    return NextResponse.json<AuthResponse>(
      {
        success: false,
        message: "Invalid JSON payload",
      },
      {
        status: 400,
      }
    );
  }

  const parsed = TutorRequestSchema.safeParse(raw);

  if (!parsed.success) {
    return NextResponse.json<AiTutorResponse>(
      {
        success: false,
        answer: parsed.error.issues[0]?.message ?? "Your question couldn't be read. Please try again.",
        accessAllowed: true,
      },
      { status: 400 }
    );
  }

  const message = parsed.data.message ?? "";
  const requestedGrade = parsed.data.grade ?? undefined;
  const lessonId = parsed.data.lessonId ?? undefined;
  const lessonTitle = parsed.data.lessonTitle ?? "";
  const topic = parsed.data.topic ?? undefined;
  const conversationHistory = parsed.data.conversationHistory ?? [];

  if (!message.trim()) {
    return NextResponse.json<AiTutorResponse>(
      {
        success: false,
        answer: "Please type a question for your AI Tutor. 🤖",
        accessAllowed: true,
      },
      {
        status: 400,
      }
    );
  }

  // --------------------------------------------------
  // 3. Grade access validation
  // --------------------------------------------------
  //
  // Never trust the grade coming from the browser.
  // The database grade is authoritative.
  //

  const { grade: studentGradeId } = await studentGrade(session.userId);

  if (
    requestedGrade &&
    requestedGrade !== studentGradeId
  ) {
    const response: AiTutorResponse = {
      success: true,

      answer:
        "🔒 This grade is locked for your account. " +
        "Please log in or purchase this grade to continue learning. 🎓",

      grade: studentGradeId,

      lessonId,

      accessAllowed: false,

      requiresPurchase: true,
    };

    return NextResponse.json(response);
  }

  // --------------------------------------------------
  // 3b. Daily question allowance for the membership level
  //     (no limit while billing is off). Spent before the call to Groq and
  //     given back if Groq fails, so a failed answer never costs a question.
  // --------------------------------------------------

  const access = await accessFor(session);
  const { limits } = access;

  if (!access.hasMembership) {
    const response: AiTutorResponse = {
      success: true,
      answer: "🔒 The AI Tutor is part of your membership. Start your free trial or choose a plan to ask me anything! 🚀",
      grade: studentGradeId,
      lessonId,
      accessAllowed: false,
      requiresPurchase: true,
    };
    return NextResponse.json(response);
  }
  const allowance = {
    userId: session.userId,
    feature: AI_TUTOR_FEATURE,
    periodKey: dayKey(new Date()),
  };
  const spent = await consumeAllowance(billingDb, { ...allowance, limit: limits.aiTutorPerDay });

  if (!spent.allowed) {
    const response: AiTutorResponse = {
      success: true,
      answer:
        `🔒 You've used all ${limits.aiTutorPerDay} AI Tutor questions for today. ` +
        "They come back tomorrow, or upgrade your membership for more questions every day. 🚀",
      grade: studentGradeId,
      lessonId,
      accessAllowed: false,
      requiresPurchase: true,
      quota: { used: spent.used, limit: limits.aiTutorPerDay },
    };
    return NextResponse.json(response);
  }

  // --------------------------------------------------
  // 4. Learner profile (best-effort: the tutor still
  //    answers if the profile cannot be built)
  // --------------------------------------------------

  let learnerContext: string | undefined;
  let resolvedLessonTitle: string | null = null;
  let resolvedTopic: string | undefined;

  try {
    const state = await loadLearnerState(session.userId);
    const context = buildTutorContext(state, lessonId);
    learnerContext = context.text;
    resolvedLessonTitle = context.lessonTitle;
    resolvedTopic = context.topic?.chapterTitle ?? undefined;
  } catch (err) {
    console.error("[AI Tutor] learner profile unavailable:", err);
  }

  // --------------------------------------------------
  // 5. Call Groq AI Tutor
  // --------------------------------------------------

  try {
    const answer = await getTutorResponse({
      grade: studentGradeId,

      // The curriculum's own title wins over whatever the browser sent.
      lessonTitle: resolvedLessonTitle ?? clientLabel(lessonTitle),

      topic: resolvedTopic ?? (clientLabel(topic) || undefined),

      userMessage: message.trim(),

      history: conversationHistory.slice(-10),

      learnerContext,
    });

    // --------------------------------------------------
    // 6. Return successful response
    // --------------------------------------------------

    const response: AiTutorResponse = {
      success: true,

      answer,

      grade: studentGradeId,

      lessonId,

      accessAllowed: true,

      quota: { used: spent.used, limit: limits.aiTutorPerDay },
    };

    return NextResponse.json(response);
  } catch (error) {
    // IMPORTANT:
    // This is Groq, not OpenAI.

    console.error(
      "[AI Tutor] Groq provider error:",
      error
    );

    await releaseAllowance(billingDb, allowance).catch((err) =>
      console.error("[AI Tutor] could not return the question to the allowance:", err)
    );

    // --------------------------------------------------
    // 7. Friendly fallback response
    // --------------------------------------------------

    const busy = error instanceof GroqError && error.kind === "rate-limited";
    const upstream = error instanceof GroqError;

    const response: AiTutorResponse = {
      success: false,

      answer: busy
        ? "🤖 Your AI Tutor is helping lots of students right now. Please try again in a moment."
        : "🤖 Oops! I couldn't connect to your AI Tutor right now. " +
          "Please try again in a moment.",
    };

    return NextResponse.json(response, {
      status: busy ? 429 : upstream ? 503 : 500,
    });
  }
}
