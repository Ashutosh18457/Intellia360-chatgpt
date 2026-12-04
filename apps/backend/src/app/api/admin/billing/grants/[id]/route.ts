/**
 * DELETE /api/admin/billing/grants/[id] — ADMIN: revoke a complimentary grant.
 * The row stays, marked revoked, so the history remains.
 */
import { NextRequest } from "next/server";
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { billingDb } from "@/lib/billing/deps";
import { revokeGrant } from "@/lib/billing/admin";
import { billingErrorResponse, ok } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

type Params = { params: Promise<{ id: string }> };

export async function DELETE(request: NextRequest, { params }: Params) {
  const { session, errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;
  const { id } = await params;
  try {
    const grant = await revokeGrant(billingDb, id, new Date());
    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "billing.grant.revoke",
      entityType: "MembershipGrant",
      entityId: id,
      summary: `Revoked ${grant.tier} grant for user ${grant.userId}`,
      request,
    });
    return ok(grant, "Grant revoked");
  } catch (err) {
    return billingErrorResponse(err, "admin/billing/grants");
  }
}
