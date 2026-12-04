/**
 * DELETE /api/billing/family/[learnerId] — unlink a child from the caller's
 * account. Plans already bought for them keep running until they end.
 */
import { NextRequest } from "next/server";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { billingDb } from "@/lib/billing/deps";
import { unlink } from "@/lib/billing/family";
import { billingErrorResponse, ok } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

type Params = { params: Promise<{ learnerId: string }> };

export async function DELETE(request: NextRequest, { params }: Params) {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;
  const { learnerId } = await params;

  try {
    await unlink(billingDb, session.userId, learnerId);
    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "billing.family.unlink",
      entityType: "FamilyLink",
      entityId: learnerId,
      summary: `Unlinked learner ${learnerId} from ${session.email}`,
      request,
    });
    return ok(null, "Child unlinked");
  } catch (err) {
    return billingErrorResponse(err, "billing/family/unlink");
  }
}
