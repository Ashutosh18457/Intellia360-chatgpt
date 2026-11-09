/**
 * POST /api/admin/billing/reconcile — ADMIN: re-read every open purchase from
 * Razorpay (up to 200, least recently updated first) and repair any drift a
 * missed webhook left. Safe to run at any time.
 */
import { NextRequest } from "next/server";
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { liveDeps } from "@/lib/billing/deps";
import { reconcileAll } from "@/lib/billing/admin";
import { billingErrorResponse, ok } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

export async function POST(request: NextRequest) {
  const { session, errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;
  try {
    const result = await reconcileAll(liveDeps());
    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "billing.reconcile",
      entityType: "MembershipSubscription",
      summary: `Synced ${result.checked} purchase(s) with Razorpay, ${result.failed} failed`,
      request,
    });
    return ok(result, `Synced ${result.checked} purchase(s)`);
  } catch (err) {
    return billingErrorResponse(err, "admin/billing/reconcile");
  }
}
