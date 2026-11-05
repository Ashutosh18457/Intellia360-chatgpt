/**
 * GET /api/student/adaptive-learning/recommendations[?limit=3]
 *
 * The signed-in student's recommended next activities, most urgent first,
 * each with a plain-language reason.
 */
import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { requireMembership } from "@/lib/billing/guards";
import { getAdaptiveOverview } from "@/lib/adaptive/service";
import { accessFor } from "@/lib/billing/guards";
import type { AuthResponse } from "@intellia360/shared/types/auth";
import type { RecommendationsResponse } from "@intellia360/shared/types/api/adaptive-learning";

const QuerySchema = z.object({
  limit: z.coerce.number().int().min(1).max(20).optional(),
});

export async function GET(request: NextRequest) {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;
  const needsPlan = await requireMembership(session);
  if (needsPlan) return needsPlan;

  const parsed = QuerySchema.safeParse({ limit: request.nextUrl.searchParams.get("limit") ?? undefined });
  if (!parsed.success) {
    return NextResponse.json<AuthResponse>(
      { success: false, message: "limit must be a whole number from 1 to 20" },
      { status: 400 }
    );
  }

  try {
    const [overview, access] = await Promise.all([getAdaptiveOverview(session.userId), accessFor(session)]);
    const locked = !access.limits.learningPath;
    const recommendations = locked
      ? []
      : overview.recommendations.slice(0, parsed.data.limit ?? overview.recommendations.length);
    return NextResponse.json<AuthResponse<RecommendationsResponse>>(
      {
        success: true,
        message: "OK",
        data: {
          grade: overview.grade,
          status: overview.status,
          recommendations,
          ...(locked ? { recommendationsLocked: true } : {}),
        },
      },
      { status: 200, headers: { "Cache-Control": "no-store" } }
    );
  } catch (err) {
    console.error("[student/adaptive-learning/recommendations]", err);
    return NextResponse.json<AuthResponse>(
      { success: false, message: "Recommendations are unavailable right now." },
      { status: 500 }
    );
  }
}
