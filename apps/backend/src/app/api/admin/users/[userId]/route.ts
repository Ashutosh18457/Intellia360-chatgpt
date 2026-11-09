/**
 * GET    /api/admin/users/[userId]   — fetch a single user (ADMIN only)
 * PATCH  /api/admin/users/[userId]   — update name or a student's grade, or
 *                                      restore a deactivated account (role
 *                                      changes go to /role)
 * DELETE /api/admin/users/[userId]   — deactivate a user (ADMIN only; not self)
 *
 * Deletion policy
 * ───────────────
 * DELETE performs a *soft* delete: it stamps `deletedAt` and leaves the row in
 * place. A hard delete cascades through completed_lessons, completed_activities,
 * quiz_attempts, unlocked_badges, mission_progress, daily_quiz_attempts and
 * notifications — a learner's entire history, unrecoverable, with a single
 * click and no audit trail.
 *
 * Permanent deletion is still available for genuine erasure requests, but only
 * as a second, explicit step (`?permanent=true` on an already-deactivated
 * account), and the audit entry records how much history it destroyed.
 */
import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { db } from "@/lib/db";
import { recordAudit } from "@/lib/audit";
import { StudentGradeSchema } from "@/lib/student/grade";
import { DEFAULT_STUDENT_GRADE } from "@intellia360/shared/content/grades";
import type { AuthResponse } from "@intellia360/shared/types/auth";

type Params = { params: Promise<{ userId: string }> };

// ── GET ───────────────────────────────────────────────────────────────────────
export async function GET(_req: NextRequest, { params }: Params) {
  const { errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;

  const { userId } = await params;

  const user = await db.user.findUnique({
    where:  { id: userId },
    select: {
      id:            true,
      name:          true,
      email:         true,
      role:          true,
      requestedRole: true,
      emailVerified: true,
      createdAt:     true,
      updatedAt:     true,
      deletedAt:     true,
    },
  });

  if (!user) {
    return NextResponse.json<AuthResponse>(
      { success: false, message: "User not found" },
      { status: 404 }
    );
  }

  return NextResponse.json(
    {
      success: true,
      message: "OK",
      data: {
        ...user,
        createdAt:      user.createdAt.toISOString(),
        updatedAt:      user.updatedAt.toISOString(),
        deletedAt:      user.deletedAt?.toISOString() ?? null,
        pendingUpgrade: user.requestedRole !== null && user.requestedRole !== user.role,
      },
    },
    { status: 200 }
  );
}

// ── PATCH (name, grade, full access, or restore) ──────────────────────────────
const PatchSchema = z.object({
  name: z.string().min(2, "Name must be at least 2 characters").optional(),
  /**
   * The student's grade: the same field the student changes on their Profile
   * page, so every student screen follows it from their next page load.
   */
  grade: StudentGradeSchema.optional(),
  /**
   * Demo account: the whole site without paying (as an administrator gets it)
   * and every grade, switched from the student's header.
   */
  fullAccess: z.boolean().optional(),
  /** Clears `deletedAt`, bringing a deactivated account back with its history. */
  restore: z.boolean().optional(),
}).refine(
  (v) => v.name !== undefined || v.grade !== undefined || v.fullAccess !== undefined || v.restore !== undefined,
  { message: "Provide a name, grade or fullAccess to update, or restore: true" }
);

export async function PATCH(req: NextRequest, { params }: Params) {
  const { session, errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;

  const { userId } = await params;
  const body   = await req.json().catch(() => ({}));
  const result = PatchSchema.safeParse(body);

  if (!result.success) {
    return NextResponse.json<AuthResponse>(
      {
        success: false,
        message: "Validation failed",
        errors:  result.error.flatten().fieldErrors as Record<string, string[]>,
      },
      { status: 422 }
    );
  }

  const existing = await db.user.findUnique({
    where:  { id: userId },
    select: { id: true, name: true, email: true, role: true, deletedAt: true },
  });

  if (!existing) {
    return NextResponse.json<AuthResponse>(
      { success: false, message: "User not found" },
      { status: 404 }
    );
  }

  const { name, grade, fullAccess, restore } = result.data;

  const updated = await db.user.update({
    where:  { id: userId },
    data:   {
      ...(name !== undefined ? { name } : {}),
      ...(restore ? { deletedAt: null } : {}),
    },
    select: { id: true, name: true, email: true, role: true, deletedAt: true },
  });

  // Grade and full access live on the student profile. Every account gets one
  // at sign-up; one made before that rule gets it now, with nothing earned yet.
  const touchesProfile = grade !== undefined || fullAccess !== undefined;
  let before: { grade: string | null; fullAccess: boolean } | null = null;
  let after: { grade: string | null; fullAccess: boolean } | null = null;
  if (touchesProfile) {
    const profile = await db.studentProfile.findUnique({ where: { userId }, select: { grade: true, fullAccess: true } });
    before = { grade: profile?.grade ?? null, fullAccess: profile?.fullAccess === true };
    const changes = {
      ...(grade !== undefined ? { grade } : {}),
      ...(fullAccess !== undefined ? { fullAccess } : {}),
    };
    const saved = await db.studentProfile.upsert({
      where:  { userId },
      create: {
        userId,
        grade: grade ?? DEFAULT_STUDENT_GRADE,
        fullAccess: fullAccess === true,
        xpPoints: 0,
        learningGems: 0,
        streakDays: 1,
        lastActiveDate: new Date(),
      },
      update: changes,
      select: { grade: true, fullAccess: true },
    });
    after = { grade: saved.grade, fullAccess: saved.fullAccess === true };
  }

  const changes = [
    ...(name !== undefined && name !== existing.name ? [`renamed to "${updated.name}"`] : []),
    ...(before && after && after.grade !== before.grade ? [`moved from ${before.grade ?? "no grade"} to ${after.grade}`] : []),
    ...(before && after && after.fullAccess !== before.fullAccess
      ? [after.fullAccess ? "gave full access (demo account)" : "removed full access"]
      : []),
  ];

  await recordAudit({
    actor: { userId: session.userId, email: session.email, role: session.role },
    action: restore
      ? "user.restore"
      : fullAccess !== undefined
        ? "user.full-access"
        : grade !== undefined
          ? "user.grade"
          : "user.update",
    entityType: "User",
    entityId: userId,
    summary: restore
      ? `Restored deactivated account ${existing.email}`
      : `Updated ${existing.email}: ${changes.join("; ") || "no change"}`,
    before: { name: existing.name, deletedAt: existing.deletedAt, ...(before ?? {}) },
    after:  { name: updated.name,  deletedAt: updated.deletedAt,  ...(after ?? {}) },
    request: req,
  });

  return NextResponse.json<AuthResponse<typeof updated & { grade?: string | null; fullAccess?: boolean }>>(
    {
      success: true,
      message: restore ? "User restored" : "User updated",
      data: after ? { ...updated, ...after } : updated,
    },
    { status: 200 }
  );
}

// ── DELETE ────────────────────────────────────────────────────────────────────
export async function DELETE(req: NextRequest, { params }: Params) {
  const { errorResponse, session } = await requireAdminSession();
  if (errorResponse) return errorResponse;

  const { userId } = await params;
  const permanent = req.nextUrl.searchParams.get("permanent") === "true";

  if (session.userId === userId) {
    return NextResponse.json<AuthResponse>(
      { success: false, message: "You cannot delete your own account." },
      { status: 400 }
    );
  }

  const target = await db.user.findUnique({
    where:  { id: userId },
    select: { id: true, name: true, email: true, role: true, deletedAt: true },
  });

  if (!target) {
    return NextResponse.json<AuthResponse>(
      { success: false, message: "User not found" },
      { status: 404 }
    );
  }

  /* ── Permanent erasure — deliberately a second step ────────────────────── */
  if (permanent) {
    if (target.deletedAt === null) {
      return NextResponse.json<AuthResponse>(
        {
          success: false,
          message:
            "Deactivate this account first. Permanent deletion destroys all " +
            "progress, quiz and badge history and cannot be undone.",
        },
        { status: 409 }
      );
    }

    // Count what is about to be destroyed so the audit entry records the scale
    // of the loss even though the rows themselves are gone.
    const [lessons, activities, quizzes, badges, dailyQuizzes] = await Promise.all([
      db.completedLesson.count({ where: { userId } }),
      db.completedActivity.count({ where: { userId } }),
      db.quizAttempt.count({ where: { userId } }),
      db.unlockedBadge.count({ where: { userId } }),
      db.dailyQuizAttempt.count({ where: { userId } }),
    ]);

    await db.user.delete({ where: { id: userId } });

    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "user.delete.permanent",
      entityType: "User",
      entityId: userId,
      summary: `Permanently deleted ${target.email} (${target.role})`,
      before: {
        user: target,
        destroyedHistory: { lessons, activities, quizzes, badges, dailyQuizzes },
      },
      request: req,
    });

    return NextResponse.json<AuthResponse>(
      { success: true, message: "User permanently deleted" },
      { status: 200 }
    );
  }

  /* ── Soft delete (default) ────────────────────────────────────────────── */
  if (target.deletedAt !== null) {
    return NextResponse.json<AuthResponse>(
      { success: true, message: "User is already deactivated" },
      { status: 200 }
    );
  }

  await db.user.update({ where: { id: userId }, data: { deletedAt: new Date() } });

  await recordAudit({
    actor: { userId: session.userId, email: session.email, role: session.role },
    action: "user.deactivate",
    entityType: "User",
    entityId: userId,
    summary: `Deactivated ${target.email} (${target.role})`,
    before: { deletedAt: null },
    after:  { deletedAt: new Date().toISOString() },
    request: req,
  });

  return NextResponse.json<AuthResponse>(
    {
      success: true,
      message: "User deactivated — their history is retained and the account can be restored.",
    },
    { status: 200 }
  );
}
