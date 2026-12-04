/**
 * GET  /api/admin/billing/grants — ADMIN: complimentary access given so far.
 * POST /api/admin/billing/grants — ADMIN: give one, or one to every learner.
 *   Body: { email, tier: CORE | PLUS | ULTRA | INTELLIAPLAY, days, reason? }
 *      or { allLearners: true, tier, days, reason? }  — every student and parent account
 */
import { NextRequest } from "next/server";
import { z } from "zod";
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { billingDb } from "@/lib/billing/deps";
import { adminGrants, createGrant, createGrantForAllLearners } from "@/lib/billing/admin";
import { billingErrorResponse, ok, readJson, validationError } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

const GrantSchema = z.union([
  z.object({
    allLearners: z.literal(true),
    tier: z.enum(["CORE", "PLUS", "ULTRA", "INTELLIAPLAY"]),
    days: z.number().int(),
    reason: z.string().max(300).optional().nullable(),
  }),
  z.object({
    email: z.string().email().max(200),
    tier: z.enum(["CORE", "PLUS", "ULTRA", "INTELLIAPLAY"]),
    days: z.number().int(),
    reason: z.string().max(300).optional().nullable(),
  }),
]);

export async function GET() {
  const { errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;
  try {
    return ok(await adminGrants(billingDb));
  } catch (err) {
    return billingErrorResponse(err, "admin/billing/grants");
  }
}

export async function POST(request: NextRequest) {
  const { session, errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;

  const parsed = GrantSchema.safeParse(await readJson(request));
  if (!parsed.success) return validationError(parsed.error.issues[0]?.message ?? "Invalid grant");

  try {
    if ("allLearners" in parsed.data) {
      const count = await createGrantForAllLearners(billingDb, session, parsed.data, new Date());
      await recordAudit({
        actor: { userId: session.userId, email: session.email, role: session.role },
        action: "billing.grant.create_all",
        entityType: "MembershipGrant",
        summary: `Granted ${parsed.data.tier} to all ${count} learner(s) for ${parsed.data.days} day(s)`,
        request,
      });
      return ok({ count }, `Access given to ${count} learner${count === 1 ? "" : "s"}`, 201);
    }
    const grant = await createGrant(billingDb, session, parsed.data, new Date());
    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "billing.grant.create",
      entityType: "MembershipGrant",
      entityId: grant.id,
      summary: `Granted ${grant.tier} to ${parsed.data.email} for ${parsed.data.days} day(s)`,
      after: grant,
      request,
    });
    return ok(grant, "Access granted", 201);
  } catch (err) {
    return billingErrorResponse(err, "admin/billing/grants");
  }
}
