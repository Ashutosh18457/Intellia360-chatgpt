import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { z } from "zod";
import { requireStudentSession } from "@/lib/student/require-student-session";
import type { AuthResponse } from "@intellia360/shared/types/auth";
import type { AiTutorResponse } from "@intellia360/shared/types/api/aiTutor";
import {
  askPythonTutor,
  parseVerifiedGradeInt,
  PythonTutorError,
} from "@/lib/ai/pythonTutorClient";
import {
  captureTutorMemorySnapshot,
  commitTutorMemoryExchange,
} from "@/lib/ai/tutorMemory";
import { loadLearnerState, studentGrade } from "@/lib/adaptive/service";
import { buildTutorContext } from "@/lib/adaptive/tutor-context";
import { billingDb } from "@/lib/billing/deps";
import { accessFor } from "@/lib/billing/guards";
import { AI_TUTOR_FEATURE, consumeAllowance, dayKey, releaseAllowance } from "@/lib/billing/quota";

/**
 * POST /api/student/ai-tutor
 *
 * Secure AI Tutor endpoint integrating the independent Python AI Tutor service.
 *
 * Flow:
 * 1. Authenticate student
 * 2. Validate the request body
 * 3. Enforce database-authoritative grade and authorized grade switching
 * 4. Enforce membership and daily quota allowance before calling Python
 * 5. Resolve verified local curriculum mapping (without sending PII or learner profile to Python)
 * 6. Send signed internal request to POST /v1/tutor/ask (omitting unverified browser history)
 * 7. Map response cleanly and refund reserved quota exactly once on refundable failures
 */

const TutorRequestSchema = z.object({
  message: z.string().max(1000, "Please keep your question under 1000 characters.").nullish(),
  grade: z.string().max(20).nullish(),
  conversationId: z
    .string()
    .regex(/^[A-Za-z0-9_-]{8,64}$/, "Invalid conversation identifier.")
    .nullish(),
  lessonId: z.string().max(200).nullish(),
  lessonTitle: z.string().max(200).nullish(),
  topic: z.string().max(200).nullish(),
  conversationHistory: z
    .array(z.object({ sender: z.enum(["bot", "user"]), text: z.string().max(4000) }))
    .max(50)
    .nullish(),
});

function logSanitizedTutorEvent(payload: {
  requestId: string;
  verifiedGrade: string;
  applicationStatus: string;
  httpStatus: number;
  latencyMs: number;
  errorCategory?: string;
  quotaOutcome: string;
}) {
  console.info("[AI Tutor]", JSON.stringify(payload));
}

export async function POST(request: NextRequest) {
  const started = Date.now();

  // --------------------------------------------------
  // 1. Authenticate student
  // --------------------------------------------------

  const { session, errorResponse } = await requireStudentSession();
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
      { status: 400 }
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

  const message = (parsed.data.message ?? "").trim();
  const requestedGrade = parsed.data.grade ?? undefined;
  const requestedConversationId = parsed.data.conversationId ?? undefined;
  const lessonId = parsed.data.lessonId ?? undefined;
  // Unverified browser-supplied `conversationHistory`, `lessonTitle`, and `topic` are never forwarded;
  // only server-managed verified history scoped to `(userId, verifiedGrade, conversationId)` is used.

  if (!message) {
    return NextResponse.json<AiTutorResponse>(
      {
        success: false,
        answer: "Please type a question for your AI Tutor. 🤖",
        accessAllowed: true,
      },
      { status: 400 }
    );
  }

  // --------------------------------------------------
  // 3. Authoritative database grade validation
  // --------------------------------------------------

  const { grade: studentGradeId } = await studentGrade(session.userId);

  try {
    parseVerifiedGradeInt(studentGradeId);
  } catch {
    return NextResponse.json<AiTutorResponse>(
      {
        success: false,
        answer: "Your grade selection could not be verified. Please update your grade and try again.",
        accessAllowed: false,
      },
      { status: 400 }
    );
  }

  if (requestedGrade && requestedGrade !== studentGradeId) {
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
  // 4. Membership and daily quota allowance enforcement
  // --------------------------------------------------

  const access = await accessFor(session);
  const { limits } = access;

  if (!access.hasMembership) {
    const response: AiTutorResponse = {
      success: true,
      answer:
        "🔒 The AI Tutor is part of your membership. Start your free trial or choose a plan to ask me anything! 🚀",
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

  const allowanceReserved = spent.allowed && limits.aiTutorPerDay !== null;
  let allowanceRefunded = false;
  let quotaOutcome: "consumed" | "unrestricted" | "refunded" | "refund_failed" =
    allowanceReserved ? "consumed" : "unrestricted";

  async function refundReservedAllowanceOnce(): Promise<void> {
    if (!allowanceReserved || allowanceRefunded) {
      return;
    }
    allowanceRefunded = true;
    try {
      await releaseAllowance(billingDb, allowance);
      quotaOutcome = "refunded";
    } catch (err) {
      quotaOutcome = "refund_failed";
      console.error(
        "[AI Tutor] failed to refund reserved quota allowance:",
        err instanceof Error ? err.name : "UnknownError"
      );
    }
  }

  // --------------------------------------------------
  // 5. Verified curriculum subject & aiContext lookup (best-effort; never forwards PII or learner profile)
  // --------------------------------------------------

  let verifiedSubject: string | undefined;
  let verifiedAiContext: string | undefined;
  try {
    const state = await loadLearnerState(session.userId);
    const context = buildTutorContext(state, lessonId);
    if (context.topic !== null) {
      const topicSubject = (context.topic as { subject?: unknown }).subject;
      verifiedSubject =
        typeof topicSubject === "string" && /^[a-z][a-z0-9_-]{1,63}$/.test(topicSubject.trim())
          ? topicSubject.trim()
          : "math";
      if (context.topic.aiContext) {
        const cleanedAiContext = context.topic.aiContext
          .replace(/[\x00-\x08\x0a-\x1f\x7f]/g, " ")
          .replace(/\s+/g, " ")
          .trim()
          .slice(0, 1_500);
        if (cleanedAiContext) {
          verifiedAiContext = cleanedAiContext;
        }
      }
    }
  } catch (err) {
    console.error(
      "[AI Tutor] local curriculum metadata lookup unavailable:",
      err instanceof Error ? err.name : "UnknownError"
    );
  }

  // --------------------------------------------------
  // 6. Call independent Python AI Tutor service with server-verified memory snapshot
  // --------------------------------------------------

  const memorySnapshot = captureTutorMemorySnapshot({
    userId: session.userId,
    verifiedGrade: studentGradeId,
    conversationId: requestedConversationId,
  });

  try {
    const result = await askPythonTutor({
      question: message,
      verifiedGrade: studentGradeId,
      ...(verifiedSubject ? { subject: verifiedSubject } : {}),
      ...(verifiedAiContext ? { aiContext: verifiedAiContext } : {}),
      ...(memorySnapshot.history.length > 0
        ? { conversationHistory: memorySnapshot.history }
        : {}),
    });

    commitTutorMemoryExchange(memorySnapshot, {
      question: message,
      answer: result.answer,
      status: result.status,
    });

    logSanitizedTutorEvent({
      requestId: result.requestId,
      verifiedGrade: studentGradeId,
      applicationStatus: result.status,
      httpStatus: 200,
      latencyMs: Date.now() - started,
      quotaOutcome,
    });

    const response: AiTutorResponse = {
      success: true,
      status: result.status,
      requestId: result.requestId,
      conversationId: memorySnapshot.conversationId,
      answer: result.answer,
      grade: studentGradeId,
      lessonId,
      accessAllowed: true,
      citations: result.status === "success" ? result.citations : [],
      diagram: result.status === "success" ? result.diagram ?? null : null,
      quota: { used: spent.used, limit: limits.aiTutorPerDay },
    };
    return NextResponse.json(response);
  } catch (error) {
    await refundReservedAllowanceOnce();

    if (error instanceof PythonTutorError) {
      const statusMap: Record<PythonTutorError["kind"], number> = {
        overloaded: 429,
        timeout: 504,
        "model-failed": 502,
        "invalid-response": 502,
        "invalid-request": error.applicationStatus === "invalid_query" ? 400 : 502,
        "not-configured": 503,
        "auth-failed": 503,
        conflict: 503,
        upstream: 503,
      };
      const httpStatus = statusMap[error.kind];
      const friendlyAnswer =
        error.kind === "overloaded"
          ? "🤖 Your AI Tutor is helping lots of students right now. Please try again in a moment."
          : error.kind === "timeout"
            ? "🤖 Your AI Tutor took too long to respond. Please try again in a moment."
            : error.kind === "invalid-request" && error.applicationStatus === "invalid_query"
              ? "Your question couldn't be processed cleanly. Please rephrase and try again."
              : "🤖 Oops! I couldn't connect to your AI Tutor right now. Please try again in a moment.";

      logSanitizedTutorEvent({
        requestId: error.requestId,
        verifiedGrade: studentGradeId,
        applicationStatus: error.applicationStatus ?? error.kind,
        httpStatus,
        latencyMs: Date.now() - started,
        errorCategory: error.kind,
        quotaOutcome,
      });

      const response: AiTutorResponse = {
        success: false,
        answer: friendlyAnswer,
        ...(error.applicationStatus ? { status: error.applicationStatus } : {}),
        requestId: error.requestId,
        ...(error.applicationStatus === "invalid_query" ? { accessAllowed: true } : {}),
      };
      return NextResponse.json(response, { status: httpStatus });
    }

    logSanitizedTutorEvent({
      requestId: "unknown",
      verifiedGrade: studentGradeId,
      applicationStatus: "internal_error",
      httpStatus: 500,
      latencyMs: Date.now() - started,
      errorCategory: error instanceof Error ? error.name : "UnknownError",
      quotaOutcome,
    });

    const response: AiTutorResponse = {
      success: false,
      answer: "🤖 Oops! I couldn't connect to your AI Tutor right now. Please try again in a moment.",
    };
    return NextResponse.json(response, { status: 500 });
  }
}
