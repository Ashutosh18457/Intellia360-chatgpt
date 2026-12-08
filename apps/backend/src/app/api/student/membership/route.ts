/**
 * GET /api/student/membership — what the signed-in learner can use right now:
 * membership level, IntelliaPlay, the limits that follow from them and today's
 * AI Tutor usage. The portal uses it to show locks; every limit is also
 * enforced by the route it applies to.
 */
import { requireStudentSession } from "@/lib/student/require-student-session";
import { billingDb } from "@/lib/billing/deps";
import { membershipAccess } from "@/lib/billing/access";
import { billingErrorResponse, ok } from "@/lib/billing/http";
import type { MembershipAccess } from "@intellia360/shared/types/api/billing";

export async function GET() {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;
  try {
    return ok<MembershipAccess>(await membershipAccess(billingDb, session, new Date()));
  } catch (err) {
    return billingErrorResponse(err, "student/membership");
  }
}
