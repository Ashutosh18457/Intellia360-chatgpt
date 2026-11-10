/**
 * POST /api/billing/verify — Razorpay Checkout's success handler result.
 *
 * Body: { recordId, razorpay_payment_id, razorpay_signature,
 *         razorpay_subscription_id?, razorpay_order_id? }.
 * The signature is checked against the subscription/order id this API stored,
 * then the purchase is re-read from Razorpay. Webhooks confirm the same thing
 * independently; whichever arrives first grants access.
 */
import { NextRequest } from "next/server";
import { z } from "zod";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { liveDeps } from "@/lib/billing/deps";
import { verifyCheckout } from "@/lib/billing/checkout";
import { toSubscriptionView } from "@/lib/billing/subscriptions";
import { billingErrorResponse, ok, readJson, validationError } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

const VerifySchema = z.object({
  recordId: z.string().min(1).max(64),
  razorpay_payment_id: z.string().regex(/^pay_[A-Za-z0-9]+$/),
  razorpay_signature: z.string().regex(/^[0-9a-f]{64}$/i),
  razorpay_subscription_id: z.string().max(64).optional(),
  razorpay_order_id: z.string().max(64).optional(),
});

export async function POST(request: NextRequest) {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;

  const parsed = VerifySchema.safeParse(await readJson(request));
  if (!parsed.success) return validationError("The payment details are incomplete.");

  try {
    const deps = liveDeps();
    const record = await verifyCheckout(deps, session, parsed.data);
    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "billing.checkout.verify",
      entityType: "MembershipSubscription",
      entityId: record.id,
      summary: `Paid for ${record.tier} (${record.interval.toLowerCase()}, ${record.mode}) — status ${record.status}`,
      request,
    });
    return ok(toSubscriptionView(record, new Map([[session.userId, session.name]]), deps.now()), "Payment verified");
  } catch (err) {
    return billingErrorResponse(err, "billing/verify");
  }
}
