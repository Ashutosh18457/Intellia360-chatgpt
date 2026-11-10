/**
 * GET /api/student/adaptive-learning — the signed-in student's learning overview:
 * summary, per-topic mastery, strengths, topics needing work and recommended
 * next activities, each with the reason it was recommended.
 *
 * Always the caller's own data, for the grade on their own profile; the route
 * takes no student id or grade parameter, so it cannot be pointed at anyone
 * else's record.
 */
import { NextResponse } from "next/server";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { requireMembership } from "@/lib/billing/guards";
import { getAdaptiveOverview } from "@/lib/adaptive/service";
import { accessFor } from "@/lib/billing/guards";
import type { AuthResponse } from "@intellia360/shared/types/auth";
import type { AdaptiveOverview } from "@intellia360/shared/types/api/adaptive-learning";

export async function GET() {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;
  const needsPlan = await requireMembership(session);
  if (needsPlan) return needsPlan;

  try {
    const [overview, access] = await Promise.all([getAdaptiveOverview(session.userId), accessFor(session)]);
    // Progress and mastery are for everyone; recommendations come with a membership.
    const data: AdaptiveOverview = access.limits.learningPath
      ? overview
      : { ...overview, recommendations: [], recommendationsLocked: true };
    return NextResponse.json<AuthResponse<AdaptiveOverview>>(
      { success: true, message: "OK", data },
      { status: 200, headers: { "Cache-Control": "no-store" } }
    );
  } catch (err) {
    console.error("[student/adaptive-learning]", err);
    return NextResponse.json<AuthResponse>(
      { success: false, message: "Your learning overview is unavailable right now." },
      { status: 500 }
    );
  }
}
