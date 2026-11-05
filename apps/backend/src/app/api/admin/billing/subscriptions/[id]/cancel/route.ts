/**
 * POST /api/admin/billing/subscriptions/[id]/cancel — ADMIN: cancel any
 * customer's purchase. Body { endAccessNow?: boolean }:
 *   false (default) — stop renewal; access runs to the end of the paid period
 *   true            — end access now (no refund: refunds are on /admin/payments)
 */
import { NextRequest } from "next/server";
import { z } from "zod";
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { liveDeps } from "@/lib/billing/deps";
import { adminCancelPurchase } from "@/lib/billing/admin";
import { toSubscriptionView } from "@/lib/billing/subscriptions";
import { billingErrorResponse, ok, readJson, validationError } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

type Params = { params: Promise<{ id: string }> };

const Schema = z.object({ endAccessNow: z.boolean().optional() });

export async function POST(request: NextRequest, { params }: Params) {
  const { session, errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;
  const { id } = await params;
  const parsed = Schema.safeParse(await readJson(request));
  if (!parsed.success) return validationError("Invalid request");
  const endAccessNow = parsed.data.endAccessNow === true;

  try {
    const deps = liveDeps();
    const record = await adminCancelPurchase(deps, id, endAccessNow);
    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "billing.admin.cancel",
      entityType: "MembershipSubscription",
      entityId: id,
      summary: `Cancelled ${record.tier} purchase ${record.gatewayId}${endAccessNow ? " and ended access now" : " at period end"}`,
      request,
    });
    return ok(toSubscriptionView(record, new Map(), deps.now()), endAccessNow ? "Cancelled; access has ended" : "Cancelled at the end of the period");
  } catch (err) {
    return billingErrorResponse(err, "admin/billing/cancel");
  }
}
