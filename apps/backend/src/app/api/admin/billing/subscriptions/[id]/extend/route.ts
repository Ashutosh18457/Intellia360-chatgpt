/**
 * POST /api/admin/billing/subscriptions/[id]/extend — ADMIN: give the learners
 * on a purchase `days` more access, free, from the end of what they have now.
 * Body { days }. Recorded as complimentary grants; Razorpay billing is untouched.
 */
import { NextRequest } from "next/server";
import { z } from "zod";
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { liveDeps } from "@/lib/billing/deps";
import { adminExtendPurchase } from "@/lib/billing/admin";
import { billingErrorResponse, ok, readJson, validationError } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

type Params = { params: Promise<{ id: string }> };

const Schema = z.object({ days: z.number().int() });

export async function POST(request: NextRequest, { params }: Params) {
  const { session, errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;
  const { id } = await params;
  const parsed = Schema.safeParse(await readJson(request));
  if (!parsed.success) return validationError("Enter a number of days.");

  try {
    const learners = await adminExtendPurchase(liveDeps(), session, id, parsed.data.days);
    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "billing.admin.extend",
      entityType: "MembershipSubscription",
      entityId: id,
      summary: `Extended purchase ${id} by ${parsed.data.days} day(s) for ${learners} learner(s)`,
      request,
    });
    return ok({ learners }, `Extended by ${parsed.data.days} day${parsed.data.days === 1 ? "" : "s"}`);
  } catch (err) {
    return billingErrorResponse(err, "admin/billing/extend");
  }
}
