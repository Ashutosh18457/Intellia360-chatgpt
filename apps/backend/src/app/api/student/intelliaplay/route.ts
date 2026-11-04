/**
 * GET /api/student/intelliaplay — entry check for the IntelliaPlay section.
 *
 * 200 { owned: true, endsAt } when the learner has the IntelliaPlay add-on
 * (or billing is off); 402 with the add-on to buy otherwise. Game routes added
 * to the section use requireIntelliaPlay() from src/lib/billing/guards.ts.
 */
import { requireStudentSession } from "@/lib/student/require-student-session";
import { accessFor, upgradeRequired } from "@/lib/billing/guards";
import { billingErrorResponse, ok } from "@/lib/billing/http";

export async function GET() {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;
  try {
    const access = await accessFor(session);
    if (!access.intelliaPlay) {
      return upgradeRequired("IntelliaPlay is a separate add-on.", "INTELLIAPLAY", "INTELLIAPLAY");
    }
    return ok({ owned: true, endsAt: access.intelliaPlayEndsAt, billingEnabled: access.billingEnabled });
  } catch (err) {
    return billingErrorResponse(err, "student/intelliaplay");
  }
}
