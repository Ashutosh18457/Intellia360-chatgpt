/**
 * POST /api/billing/family/code — a learner generates the code a parent
 * enters to link this account to theirs. Valid for 24 hours; a new code
 * replaces the old one.
 */
import { NextResponse } from "next/server";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { checkRateLimit } from "@/lib/auth/rate-limit";
import { billingDb } from "@/lib/billing/deps";
import { createLinkCode } from "@/lib/billing/family";
import { billingErrorResponse, ok } from "@/lib/billing/http";
import type { FamilyLinkCode } from "@intellia360/shared/types/api/billing";

export async function POST() {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;

  const limit = await checkRateLimit({
    identifier: session.userId,
    action: "family_code",
    maxAttempts: 10,
    windowMs: 60 * 60 * 1000,
  });
  if (limit.limited) {
    return NextResponse.json(
      { success: false, message: "Too many codes requested. Please try again later." },
      { status: 429, headers: { "Retry-After": String(limit.retryAfter) } }
    );
  }

  try {
    const { code, expiresAt } = await createLinkCode(billingDb, session.userId, new Date());
    return ok<FamilyLinkCode>({ code, expiresAt: expiresAt.toISOString() }, "Code created", 201);
  } catch (err) {
    return billingErrorResponse(err, "billing/family/code");
  }
}
