/**
 * GET /api/billing/me — the membership page for the signed-in payer: the
 * learners they can buy for (themselves and linked children) with what each
 * has, their purchases and their recent payments.
 */
import { requireStudentSession } from "@/lib/student/require-student-session";
import { liveDeps } from "@/lib/billing/deps";
import { billingOverview } from "@/lib/billing/checkout";
import { billingErrorResponse, ok } from "@/lib/billing/http";

export async function GET() {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;
  try {
    return ok(await billingOverview(liveDeps(), session));
  } catch (err) {
    return billingErrorResponse(err, "billing/me");
  }
}
