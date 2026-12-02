/**
 * GET /api/admin/billing/razorpay — ADMIN: whether Razorpay accepts the keys
 * and has Subscriptions enabled. Read-only: nothing is created on Razorpay.
 */
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { liveDeps } from "@/lib/billing/deps";
import { checkRazorpay } from "@/lib/billing/admin";
import { billingErrorResponse, ok } from "@/lib/billing/http";

export async function GET() {
  const { errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;
  try {
    return ok(await checkRazorpay(liveDeps()));
  } catch (err) {
    return billingErrorResponse(err, "admin/billing/razorpay");
  }
}
