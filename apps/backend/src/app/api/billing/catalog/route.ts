/**
 * GET /api/billing/catalog?country=IN&currency=INR — public.
 *
 * Prices for the pricing page in one currency: the requested one when buyers
 * in `country` may pay in it, otherwise that country's default. Amounts are
 * the price of ONE learner for one period, in minor units; family totals are
 * worked out with familyDiscountPercent (packages/shared/src/billing/plans.ts).
 */
import { NextRequest, NextResponse } from "next/server";
import { billingDb } from "@/lib/billing/deps";
import { buildCatalog } from "@/lib/billing/catalog";
import { billingErrorResponse } from "@/lib/billing/http";
import { browserCache } from "@/lib/cache-control";
import type { AuthResponse } from "@intellia360/shared/types/auth";
import type { BillingCatalog } from "@intellia360/shared/types/api/billing";

export async function GET(request: NextRequest) {
  try {
    const params = request.nextUrl.searchParams;
    const country = (params.get("country") ?? "").slice(0, 2);
    const currency = (params.get("currency") ?? "").slice(0, 3) || null;
    const data = await buildCatalog(billingDb, { country, currency });
    return NextResponse.json<AuthResponse<BillingCatalog>>(
      { success: true, message: "OK", data },
      // Prices change rarely and only by an administrator's edit.
      { status: 200, headers: { "Cache-Control": browserCache(60) } }
    );
  } catch (err) {
    return billingErrorResponse(err, "billing/catalog");
  }
}
