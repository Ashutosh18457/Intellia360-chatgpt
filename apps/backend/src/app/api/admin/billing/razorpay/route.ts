/**
 * GET /api/admin/billing/razorpay — ADMIN: whether Razorpay keys are
 * configured on this server. Read-only health check.
 */
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { razorpayKeys } from "@/lib/billing/config";
import { ok } from "@/lib/billing/http";

export async function GET() {
  const { errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;
  const keys = razorpayKeys();
  return ok({ configured: keys !== null });
}
