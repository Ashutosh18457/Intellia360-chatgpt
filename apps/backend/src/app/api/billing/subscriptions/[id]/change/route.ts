/**
 * POST /api/billing/subscriptions/[id]/change — body { tier, learnerIds }.
 * Switches level and/or learners from the next renewal.
 */
import { NextRequest } from "next/server";
import { z } from "zod";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { liveDeps } from "@/lib/billing/deps";
import { schedulePlanChange } from "@/lib/billing/checkout";
import { toSubscriptionView } from "@/lib/billing/subscriptions";
import { billingErrorResponse, ok, readJson, validationError } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

type Params = { params: Promise<{ id: string }> };

const ChangeSchema = z.object({
  tier: z.enum(["CORE", "PLUS", "ULTRA", "INTELLIAPLAY"]),
  learnerIds: z.array(z.string().min(1).max(64)).min(1).max(10),
});

export async function POST(request: NextRequest, { params }: Params) {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;
  const { id } = await params;

  const parsed = ChangeSchema.safeParse(await readJson(request));
  if (!parsed.success) return validationError("Choose a level and at least one learner.");

  try {
    const deps = liveDeps();
    const record = await schedulePlanChange(deps, session, id, parsed.data);
    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "billing.subscription.change",
      entityType: "MembershipSubscription",
      entityId: record.id,
      summary: `Scheduled ${parsed.data.tier} for ${parsed.data.learnerIds.length} learner(s) from the next renewal`,
      after: record.pendingChange,
      request,
    });
    return ok(toSubscriptionView(record, new Map(), deps.now()), "Your plan changes at the next renewal");
  } catch (err) {
    return billingErrorResponse(err, "billing/change");
  }
}
