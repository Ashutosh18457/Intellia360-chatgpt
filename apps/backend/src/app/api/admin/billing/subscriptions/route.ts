/**
 * GET /api/admin/billing/subscriptions[?status=ACTIVE&product=INTELLIAPLAY] —
 * ADMIN: the latest 200 purchases (abandoned checkouts left out unless
 * status=CREATED is asked for), with payer and learners.
 */
import { NextRequest } from "next/server";
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { db } from "@/lib/db";
import { billingDb } from "@/lib/billing/deps";
import { adminSubscriptions } from "@/lib/billing/admin";
import { billingErrorResponse, ok } from "@/lib/billing/http";

const STATUSES = new Set([
  "CREATED", "AUTHENTICATED", "ACTIVE", "PENDING", "HALTED", "PAUSED", "CANCELLED", "COMPLETED", "EXPIRED", "REFUNDED",
]);

export async function GET(request: NextRequest) {
  const { errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;
  const status = request.nextUrl.searchParams.get("status");
  const product = request.nextUrl.searchParams.get("product");
  try {
    return ok(
      await adminSubscriptions(
        billingDb,
        {
          status: status && STATUSES.has(status) ? status : null,
          product: product === "MEMBERSHIP" || product === "INTELLIAPLAY" ? product : null,
        },
        new Date()
      )
    );
  } catch (err) {
    return billingErrorResponse(err, "admin/billing/subscriptions");
  }
}
