/**
 * POST /api/billing/checkout — start a purchase.
 *
 * Body: { product, tier, interval, mode, learnerIds, country, currency, trial?, grades? }.
 * `grades` maps each learner id to the grade they study in ("grade7"); it is
 * saved to each learner's profile. Every learner needs one when it is sent.
 * `trial: true` starts a membership with the free trial: the subscription's
 * billing starts when the trial ends, and the buyer authorises a payment
 * method now (card only outside India).
 * Creates the Razorpay subscription (mode AUTO_RENEW) or order (mode PASS) and
 * returns what Razorpay Checkout needs to open. The amount is the server's,
 * from the price book; the body never carries one.
 */
import { NextRequest } from "next/server";
import { z } from "zod";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { checkRateLimit } from "@/lib/auth/rate-limit";
import { liveDeps } from "@/lib/billing/deps";
import { startCheckout } from "@/lib/billing/checkout";
import { billingErrorResponse, ok, readJson, validationError } from "@/lib/billing/http";
import { NextResponse } from "next/server";

const CheckoutSchema = z.object({
  product: z.enum(["MEMBERSHIP", "INTELLIAPLAY"]),
  tier: z.enum(["CORE", "PLUS", "ULTRA", "INTELLIAPLAY"]),
  interval: z.enum(["MONTHLY", "ANNUAL"]),
  mode: z.enum(["AUTO_RENEW", "PASS"]),
  learnerIds: z.array(z.string().min(1).max(64)).min(1).max(10),
  country: z.string().regex(/^[A-Za-z]{2}$/),
  currency: z.string().regex(/^[A-Za-z]{3}$/),
  trial: z.boolean().optional(),
  // Optional only so a page cached from before the question still works.
  grades: z.record(z.string().min(1).max(64), z.string().max(20)).optional(),
});

export async function POST(request: NextRequest) {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;

  const limit = await checkRateLimit({
    identifier: session.userId,
    action: "billing_checkout",
    maxAttempts: 20,
    windowMs: 10 * 60 * 1000,
  });
  if (limit.limited) {
    return NextResponse.json(
      { success: false, message: "Too many payment attempts. Please wait a few minutes and try again." },
      { status: 429, headers: { "Retry-After": String(limit.retryAfter) } }
    );
  }

  const parsed = CheckoutSchema.safeParse(await readJson(request));
  if (!parsed.success) return validationError(parsed.error.issues[0]?.message ?? "Invalid purchase");

  try {
    return ok(await startCheckout(liveDeps(), session, parsed.data), "Checkout ready", 201);
  } catch (err) {
    return billingErrorResponse(err, "billing/checkout");
  }
}
