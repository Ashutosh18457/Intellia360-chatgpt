/**
 * POST /api/admin/billing/subscriptions/[id]/change — ADMIN: change any
 * customer's level or learners from their next renewal, exactly as they could
 * themselves. Body { tier, learnerIds }.
 */
import { NextRequest } from "next/server";
import { z } from "zod";
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { liveDeps } from "@/lib/billing/deps";
import { adminChangePurchase } from "@/lib/billing/admin";
import { toSubscriptionView } from "@/lib/billing/subscriptions";
import { billingErrorResponse, ok, readJson, validationError } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

type Params = { params: Promise<{ id: string }> };

const Schema = z.object({
  tier: z.enum(["CORE", "PLUS", "ULTRA", "INTELLIAPLAY"]),
  learnerIds: z.array(z.string().min(1).max(64)).min(1).max(10),
});

export async function POST(request: NextRequest, { params }: Params) {
  const { session, errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;
  const { id } = await params;
  const parsed = Schema.safeParse(await readJson(request));
  if (!parsed.success) return validationError("Choose a level and at least one learner.");

  try {
    const deps = liveDeps();
    const record = await adminChangePurchase(deps, id, parsed.data);
    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "billing.admin.change",
      entityType: "MembershipSubscription",
      entityId: id,
      summary: `Scheduled ${parsed.data.tier} for ${parsed.data.learnerIds.length} learner(s) on ${record.gatewayId} from the next renewal`,
      after: record.pendingChange,
      request,
    });
    return ok(toSubscriptionView(record, new Map(), deps.now()), "The plan changes at the next renewal");
  } catch (err) {
    return billingErrorResponse(err, "admin/billing/change");
  }
}
