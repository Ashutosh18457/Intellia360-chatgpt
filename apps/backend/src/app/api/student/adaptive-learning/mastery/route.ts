/**
 * GET /api/student/adaptive-learning/mastery[?skill=fractions]
 *
 * Per-topic mastery for the signed-in student's own grade. `skill` narrows the
 * list to one topic; an unknown topic is a 404, a malformed one a 400.
 */
import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { requireStudentSession } from "@/lib/student/require-student-session";
import { requireMembership } from "@/lib/billing/guards";
import { bandPolicy, loadLearnerState, toSkillView } from "@/lib/adaptive/service";
import type { AuthResponse } from "@intellia360/shared/types/auth";
import type { MasteryResponse } from "@intellia360/shared/types/api/adaptive-learning";

const QuerySchema = z.object({
  skill: z
    .string()
    .regex(/^[a-z0-9]+(?:-[a-z0-9]+)*$/, "skill must be a lowercase topic id")
    .max(64)
    .optional(),
});

export async function GET(request: NextRequest) {
  const { session, errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;
  const needsPlan = await requireMembership(session);
  if (needsPlan) return needsPlan;

  const parsed = QuerySchema.safeParse({ skill: request.nextUrl.searchParams.get("skill") ?? undefined });
  if (!parsed.success) {
    return NextResponse.json<AuthResponse>(
      { success: false, message: parsed.error.issues[0]?.message ?? "Invalid query" },
      { status: 400 }
    );
  }

  try {
    const state = await loadLearnerState(session.userId);
    const skills = parsed.data.skill ? state.skills.filter((s) => s.skill === parsed.data.skill) : state.skills;
    if (parsed.data.skill && skills.length === 0) {
      return NextResponse.json<AuthResponse>(
        { success: false, message: "That topic isn't part of your grade." },
        { status: 404 }
      );
    }

    return NextResponse.json<AuthResponse<MasteryResponse>>(
      {
        success: true,
        message: "OK",
        data: { grade: state.grade, skills: skills.map((s) => toSkillView(state, s)), policy: bandPolicy() },
      },
      { status: 200, headers: { "Cache-Control": "no-store" } }
    );
  } catch (err) {
    console.error("[student/adaptive-learning/mastery]", err);
    return NextResponse.json<AuthResponse>(
      { success: false, message: "Topic mastery is unavailable right now." },
      { status: 500 }
    );
  }
}
