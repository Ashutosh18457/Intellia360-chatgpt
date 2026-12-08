/**
 * POST /api/billing/family/link — body { code }. A parent links the child
 * whose account generated `code`, so they can buy for them.
 */
import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { checkRateLimit } from "@/lib/auth/rate-limit";
import { billingDb } from "@/lib/billing/deps";
import { linkWithCode } from "@/lib/billing/family";
import { billingErrorResponse, ok, readJson, validationError } from "@/lib/billing/http";
import { recordAudit } from "@/lib/audit";

const LinkSchema = z.object({ code: z.string().min(4).max(20) });

export async function POST(request: NextRequest) {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;

  // Codes are short, so guessing is throttled hard.
  const limit = await checkRateLimit({
    identifier: session.userId,
    action: "family_link",
    maxAttempts: 10,
    windowMs: 15 * 60 * 1000,
  });
  if (limit.limited) {
    return NextResponse.json(
      { success: false, message: "Too many attempts. Please wait 15 minutes and try again." },
      { status: 429, headers: { "Retry-After": String(limit.retryAfter) } }
    );
  }

  const parsed = LinkSchema.safeParse(await readJson(request));
  if (!parsed.success) return validationError("Enter the code from your child's account.");

  try {
    const learnerId = await linkWithCode(billingDb, session.userId, parsed.data.code, new Date());
    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "billing.family.link",
      entityType: "FamilyLink",
      entityId: learnerId,
      summary: `Linked learner ${learnerId} to ${session.email}`,
      request,
    });
    return ok({ learnerId }, "Child linked");
  } catch (err) {
    return billingErrorResponse(err, "billing/family/link");
  }
}
