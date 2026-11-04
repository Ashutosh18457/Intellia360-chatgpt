/**
 * GET  /api/admin/billing/grants — ADMIN: complimentary access given so far.
 * POST /api/admin/billing/grants — ADMIN: give one.
 *   Body: { email, tier: CORE | PLUS | ULTRA | INTELLIAPLAY, days, reason? }
 */
import { NextRequest } from "next/server";
import { z } from "zod";
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { db } from "@/lib/db";
import { adminGrants, createGrant } from "@/lib/billing/admin";
import { billingErrorResponse, ok, readJson, validationError } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

const GrantSchema = z.object({
  email: z.string().email().max(200),
  tier: z.enum(["CORE", "PLUS", "ULTRA", "INTELLIAPLAY"]),
  days: z.number().int(),
  reason: z.string().max(300).optional().nullable(),
});

export async function GET() {
  const { errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;
  try {
    return ok(await adminGrants(db));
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
    const grant = await createGrant(db, session, parsed.data, new Date());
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
