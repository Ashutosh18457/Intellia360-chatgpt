/**
 * GET /api/admin/billing/prices — ADMIN: the current price book and family discount.
 * PUT /api/admin/billing/prices — ADMIN: edit it.
 *
 * PUT body (every part optional):
 *   {
 *     changes: [{ product, tier, interval, currency, amount }],  // amount in major units, "1799" / "47.99"
 *     removeCurrencies: ["SGD"],
 *     familyDiscountPercent: 25,
 *     trialDays: 3,                                               // 0 turns free trials off
 *     salesEnabled: true                                          // the sales switch
 *   }
 *
 * Opening sales locks the student portal for every learner without a
 * membership (trial, paid or complimentary). BILLING_ENABLED=false on the
 * server keeps sales closed whatever the switch says.
 *
 * A changed price applies to new purchases only. Existing subscribers keep the
 * price they bought at; Razorpay plans are immutable, so a new one is created
 * for the new price the first time someone buys it.
 */
import { NextRequest } from "next/server";
import { z } from "zod";
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { billingDb } from "@/lib/billing/deps";
import { adminPriceBook } from "@/lib/billing/admin";
import { applyPriceChanges, retireCurrency, setFamilyDiscount, setSalesSwitch, setTrialDays } from "@/lib/billing/catalog";
import { billingErrorResponse, ok, readJson, validationError } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

const UpdateSchema = z.object({
  changes: z
    .array(
      z.object({
        product: z.string().max(20),
        tier: z.string().max(20),
        interval: z.string().max(10),
        currency: z.string().regex(/^[A-Za-z]{3}$/),
        amount: z.union([z.string().max(20), z.number()]).transform(String),
      })
    )
    .max(400)
    .optional(),
  removeCurrencies: z.array(z.string().regex(/^[A-Za-z]{3}$/)).max(50).optional(),
  familyDiscountPercent: z.number().int().optional(),
  trialDays: z.number().int().optional(),
  salesEnabled: z.boolean().optional(),
});

export async function GET() {
  const { errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;
  try {
    return ok(await adminPriceBook(billingDb));
  } catch (err) {
    return billingErrorResponse(err, "admin/billing/prices");
  }
}

export async function PUT(request: NextRequest) {
  const { session, errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;

  const parsed = UpdateSchema.safeParse(await readJson(request));
  if (!parsed.success) return validationError(parsed.error.issues[0]?.message ?? "Invalid price update");
  const { changes = [], removeCurrencies = [], familyDiscountPercent, trialDays, salesEnabled } = parsed.data;

  try {
    const before = await adminPriceBook(billingDb);
    const now = new Date();
    const changed = await applyPriceChanges(billingDb, changes, session.email, now);
    let removed = 0;
    for (const currency of removeCurrencies) removed += await retireCurrency(billingDb, currency, now);
    if (familyDiscountPercent !== undefined && familyDiscountPercent !== before.familyDiscountPercent) {
      await setFamilyDiscount(billingDb, familyDiscountPercent, session.email);
    }
    const trialChanged = trialDays !== undefined && trialDays !== before.trialDays;
    if (trialChanged) await setTrialDays(billingDb, trialDays, session.email);
    const salesChanged = salesEnabled !== undefined && salesEnabled !== before.salesSwitch;
    if (salesChanged) await setSalesSwitch(billingDb, salesEnabled, session.email);
    const after = await adminPriceBook(billingDb);

    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "billing.prices.update",
      entityType: "PlanPrice",
      summary:
        `Price book updated: ${changed} price(s) changed` +
        (removeCurrencies.length ? `, removed ${removeCurrencies.join(", ")}` : "") +
        (familyDiscountPercent !== undefined && familyDiscountPercent !== before.familyDiscountPercent
          ? `, family discount ${before.familyDiscountPercent}% → ${familyDiscountPercent}%`
          : "") +
        (trialChanged ? `, free trial ${before.trialDays} → ${trialDays} day(s)` : "") +
        (salesChanged ? `, sales switched ${salesEnabled ? "ON" : "OFF"}` : ""),
      before: { familyDiscountPercent: before.familyDiscountPercent, trialDays: before.trialDays, salesSwitch: before.salesSwitch },
      after: { changes, removeCurrencies, familyDiscountPercent, trialDays, salesEnabled, retiredRows: removed },
      request,
    });
    return ok(
      after,
      changed || removed || familyDiscountPercent !== undefined || trialChanged || salesChanged ? "Saved" : "Nothing changed"
    );
  } catch (err) {
    return billingErrorResponse(err, "admin/billing/prices");
  }
}
