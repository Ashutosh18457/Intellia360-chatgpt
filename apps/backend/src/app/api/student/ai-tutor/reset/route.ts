import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { studentGrade } from "@/lib/adaptive/service";
import { resetTutorConversationMemory } from "@/lib/ai/tutorMemory";

const ResetBodySchema = z
  .object({
    conversationId: z
      .string()
      .regex(/^[A-Za-z0-9_-]{8,64}$/, "Invalid conversation identifier.")
      .nullish(),
  })
  .optional();

/**
 * POST /api/student/ai-tutor/reset
 *
 * Authenticated student endpoint clearing server-managed AI Tutor conversation memory
 * for the active student and verified grade (plus bumping epoch to block stale writes).
 */
export async function POST(request?: NextRequest) {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) {
    return errorResponse;
  }

  let requestedConversationId: string | undefined;
  if (request) {
    try {
      const raw = await request.json();
      const parsed = ResetBodySchema.safeParse(raw);
      if (parsed.success && parsed.data?.conversationId) {
        requestedConversationId = parsed.data.conversationId;
      }
    } catch {
      // Empty or non-JSON body cleanly resets all buckets for the student + verified grade.
    }
  }

  const { grade } = await studentGrade(session.userId);
  const result = resetTutorConversationMemory({
    userId: session.userId,
    verifiedGrade: grade,
    conversationId: requestedConversationId,
  });

  console.info(
    "[AI Tutor]",
    JSON.stringify({
      event: "conversation_reset",
      verifiedGrade: grade,
      clearedCount: result.clearedCount,
    })
  );

  return NextResponse.json({
    success: true,
    reset: true,
    grade,
    conversationId: result.conversationId,
  });
}
