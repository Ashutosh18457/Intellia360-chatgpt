/**
 * POST /api/billing/subscriptions/[id]/cancel — stop auto-renewal of one of
 * the caller's own plans. Access continues until the paid period ends.
 */
import { NextRequest } from "next/server";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { liveDeps } from "@/lib/billing/deps";
import { cancelPurchase } from "@/lib/billing/checkout";
import { toSubscriptionView } from "@/lib/billing/subscriptions";
import { billingErrorResponse, ok } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

type Params = { params: Promise<{ id: string }> };

export async function POST(request: NextRequest, { params }: Params) {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;
  const { id } = await params;

  try {
    const deps = liveDeps();
    const record = await cancelPurchase(deps, session, id);
    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "billing.subscription.cancel",
      entityType: "MembershipSubscription",
      entityId: record.id,
      summary: `Cancelled auto-renewal of ${record.tier} (${record.gatewayId})`,
      request,
    });
    return ok(toSubscriptionView(record, new Map(), deps.now()), "Auto-renewal cancelled");
  } catch (err) {
    return billingErrorResponse(err, "billing/cancel");
  }
}
