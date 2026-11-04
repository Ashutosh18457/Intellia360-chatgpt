/**
 * POST /api/webhooks/razorpay — Razorpay's server-to-server notifications.
 *
 * No session: authenticity comes from X-Razorpay-Signature, an HMAC of the raw
 * body with RAZORPAY_WEBHOOK_SECRET. Razorpay sends no Origin header, so the
 * CSRF check in proxy.ts lets it through. See src/lib/billing/webhooks.ts.
 *
 * Dashboard setup: Settings → Webhooks → URL https://<api>/api/webhooks/razorpay,
 * events subscription.*, order.paid, payment.captured, refund.processed.
 */
import { NextRequest, NextResponse } from "next/server";
import { liveDeps } from "@/lib/billing/deps";
import { handleWebhook } from "@/lib/billing/webhooks";

export async function POST(request: NextRequest) {
  // The signature covers the exact bytes sent: read the body as text, unparsed.
  const rawBody = await request.text();
  const result = await handleWebhook(liveDeps(), {
    rawBody,
    signature: request.headers.get("x-razorpay-signature"),
    eventId: request.headers.get("x-razorpay-event-id"),
  });
  return NextResponse.json({ success: result.status < 300, message: result.message }, { status: result.status });
}
