/**
 * GET /api/admin/billing/plans — ADMIN: every plan as configured (Core, Plus,
 * Ultra, IntelliaPlay), including the ones off sale.
 * PUT /api/admin/billing/plans — ADMIN: edit them.
 *
 * PUT body: { plans: [{ tier, name, tagline, highlights[], onSale, featured,
 *   sortOrder, limits?: { aiTutorPerDay | null, learningPath, gemMultiplier,
 *   monthlyBonusGems, prioritySupport } }] }
 *
 * Limits apply at once to everyone on that plan. Taking a plan off sale stops
 * new purchases; people already on it keep it until it ends.
 */
import { NextRequest } from "next/server";
import { z } from "zod";
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { billingDb } from "@/lib/billing/deps";
import { adminPlans, savePlans } from "@/lib/billing/state";
import { billingErrorResponse, ok, readJson, validationError } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

const LimitsSchema = z.object({
  aiTutorPerDay: z.number().int().nullable(),
  learningPath: z.boolean(),
  gemMultiplier: z.number().int(),
  monthlyBonusGems: z.number().int(),
  prioritySupport: z.boolean(),
});

const PlansSchema = z.object({
  plans: z
    .array(
      z.object({
        tier: z.enum(["CORE", "PLUS", "ULTRA", "INTELLIAPLAY"]),
        name: z.string().max(100),
        tagline: z.string().max(400),
        highlights: z.array(z.string().max(300)).max(20),
        onSale: z.boolean(),
        featured: z.boolean(),
        sortOrder: z.number().int(),
        limits: LimitsSchema.nullable().optional(),
      })
    )
    .min(1)
    .max(4),
});

export async function GET() {
  const { errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;
  try {
    return ok(await adminPlans(billingDb));
  } catch (err) {
    return billingErrorResponse(err, "admin/billing/plans");
  }
}

export async function PUT(request: NextRequest) {
  const { session, errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;

  const parsed = PlansSchema.safeParse(await readJson(request));
  if (!parsed.success) return validationError(parsed.error.issues[0]?.message ?? "Invalid plans");

  try {
    const before = await adminPlans(billingDb);
    await savePlans(billingDb, parsed.data.plans, session.email);
    const after = await adminPlans(billingDb);
    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "billing.plans.update",
      entityType: "PlanConfig",
      summary: `Plans updated: ${parsed.data.plans.map((p) => `${p.tier}${p.onSale ? "" : " (off sale)"}`).join(", ")}`,
      before: before.filter((p) => parsed.data.plans.some((u) => u.tier === p.tier)),
      after: after.filter((p) => parsed.data.plans.some((u) => u.tier === p.tier)),
      request,
    });
    return ok(after, "Plans saved");
  } catch (err) {
    return billingErrorResponse(err, "admin/billing/plans");
  }
}
