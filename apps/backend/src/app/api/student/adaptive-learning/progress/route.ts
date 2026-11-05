/**
 * GET /api/student/adaptive-learning/progress[?days=30]
 *
 * The signed-in student's progress over the last `days` days (7–90, UTC days,
 * today included): overall mastery per day, answers per day, recent quizzes
 * with the mastery change each caused, per-topic history, questions still to
 * review and what the next smart quiz will focus on.
 *
 * Read-only, and always the caller's own data for their profile grade.
 */
import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { requireMembership } from "@/lib/billing/guards";
import { getAdaptiveProgress } from "@/lib/adaptive/service";
import { PROGRESS_LIMITS } from "@/lib/adaptive/progress";
import type { AuthResponse } from "@intellia360/shared/types/auth";
import type { AdaptiveProgress } from "@intellia360/shared/types/api/adaptive-learning";

const QuerySchema = z.object({
  days: z.coerce.number().int().min(PROGRESS_LIMITS.minDays).max(PROGRESS_LIMITS.maxDays).optional(),
});

export async function GET(request: NextRequest) {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;
  const needsPlan = await requireMembership(session);
  if (needsPlan) return needsPlan;

  const parsed = QuerySchema.safeParse({ days: request.nextUrl.searchParams.get("days") ?? undefined });
  if (!parsed.success) {
    return NextResponse.json<AuthResponse>(
      {
        success: false,
        message: `days must be a whole number from ${PROGRESS_LIMITS.minDays} to ${PROGRESS_LIMITS.maxDays}`,
      },
      { status: 400 }
    );
  }

  try {
    const data = await getAdaptiveProgress(session.userId, parsed.data.days ?? PROGRESS_LIMITS.defaultDays);
    return NextResponse.json<AuthResponse<AdaptiveProgress>>(
      { success: true, message: "OK", data },
      { status: 200, headers: { "Cache-Control": "no-store" } }
    );
  } catch (err) {
    console.error("[student/adaptive-learning/progress]", err);
    return NextResponse.json<AuthResponse>(
      { success: false, message: "Your progress is unavailable right now." },
      { status: 500 }
    );
  }
}
