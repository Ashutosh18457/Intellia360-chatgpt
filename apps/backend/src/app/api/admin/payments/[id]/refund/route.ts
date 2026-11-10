/**
 * POST /api/admin/payments/[id]/refund — ADMIN: refund a Razorpay payment in
 * full. Writes a REFUNDED ledger row (the original is never edited) and ends
 * the access that payment bought.
 */
import { NextRequest } from "next/server";
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { liveDeps } from "@/lib/billing/deps";
import { refundLedgerPayment } from "@/lib/billing/refunds";
import { billingErrorResponse, ok } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

type Params = { params: Promise<{ id: string }> };

export async function POST(request: NextRequest, { params }: Params) {
  const { session, errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;
  const { id } = await params;
  try {
    const result = await refundLedgerPayment(liveDeps(), session, id);
    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "payment.refund",
      entityType: "Payment",
      entityId: id,
      summary: `Refunded payment ${id} in full (${result.refundId})`,
      request,
    });
    return ok(result, "Refund issued");
  } catch (err) {
    return billingErrorResponse(err, "admin/payments/refund");
  }
}
