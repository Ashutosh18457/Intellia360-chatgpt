/**
 * GET  /api/student/missions/rewards — the Achievements page missions, with the
 *      progress the server counted and whether this period's reward is claimed.
 * POST /api/student/missions/rewards { missionId } — claim a finished mission's XP.
 */
import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { requireMembership } from "@/lib/billing/guards";
import { db } from "@/lib/db";
import { billingDb } from "@/lib/billing/deps";
import { claimMission, missionStatuses, MissionError, type MissionStatus } from "@/lib/student/missions";
import type { AuthResponse } from "@intellia360/shared/types/auth";

const NO_STORE = { "Cache-Control": "no-store" };

export async function GET() {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;
  try {
    const data = await missionStatuses(db, session.userId, new Date());
    return NextResponse.json<AuthResponse<MissionStatus[]>>({ success: true, message: "OK", data }, { headers: NO_STORE });
  } catch (error) {
    console.error("[student/missions/rewards GET]", error);
    return NextResponse.json<AuthResponse>({ success: false, message: "An unexpected error occurred" }, { status: 500 });
  }
}

const ClaimSchema = z.object({ missionId: z.string().min(1) });

export async function POST(request: NextRequest) {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;
  const needsPlan = await requireMembership(session);
  if (needsPlan) return needsPlan;

  const parsed = ClaimSchema.safeParse(await request.json().catch(() => ({})));
  if (!parsed.success) {
    return NextResponse.json<AuthResponse>({ success: false, message: "Choose a mission." }, { status: 422 });
  }
  try {
    const data = await claimMission(db, session.userId, parsed.data.missionId, new Date());
    return NextResponse.json<AuthResponse<typeof data>>(
      { success: true, message: `+${data.xpAwarded} XP`, data },
      { headers: NO_STORE }
    );
  } catch (error) {
    if (error instanceof MissionError) {
      return NextResponse.json<AuthResponse>({ success: false, message: error.message }, { status: error.status });
    }
    console.error("[student/missions/rewards POST]", error);
    return NextResponse.json<AuthResponse>({ success: false, message: "An unexpected error occurred" }, { status: 500 });
  }
}
