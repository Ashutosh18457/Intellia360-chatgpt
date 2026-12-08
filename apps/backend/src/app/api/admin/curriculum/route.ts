/**
 * GET /api/admin/curriculum — ADMIN-only: every grade's curriculum as the
 * Lesson editor holds it (chapters, lessons, the modules each lesson opens)
 * plus how many students are in each grade.
 *
 * The admin Courses and Content Library pages used to read only their own
 * tables (courses, content_resources), which nothing fills in, so they showed
 * nothing while the editor held every grade's lessons. They now show this.
 * Read-only: lessons are changed in the editor.
 */
import { NextResponse } from "next/server";
import { requireAdminSession } from "@/lib/admin/require-admin-session";
import { db } from "@/lib/db";
import { billingDb } from "@/lib/billing/deps";
import { storeGradeExists, StoreError } from "@/lib/content/curriculum-store";
import { listGradeLessons } from "@/lib/content/lesson-catalog";
import { gradeLabel, STUDENT_GRADE_IDS } from "@intellia360/shared/content/grades";
import type { AdminCurriculumGrade, AdminCurriculumLesson } from "@intellia360/shared/types/api/admin-curriculum";
import type { AuthResponse } from "@intellia360/shared/types/auth";

async function readGrade(grade: string, students: number): Promise<AdminCurriculumGrade | null> {
  const base = { grade, title: gradeLabel(grade), students };
  try {
    if (!(await storeGradeExists(grade))) return null;
    const catalogLessons = await listGradeLessons(grade);
    const chapters = new Set(catalogLessons.map((l) => l.chapterId).filter(Boolean)).size;

    // Map CatalogLesson → AdminCurriculumLesson
    const lessons: AdminCurriculumLesson[] = catalogLessons.map((l) => ({
      id: l.id,
      title: l.title,
      chapterId: l.chapterId,
      chapterTitle: l.chapterId ?? "",
      locked: l.locked,
      modules: [],
    }));

    return { ...base, chapters, lessons };
  } catch (err) {
    // One broken curriculum file must not hide every other grade.
    console.error("[admin/curriculum] could not read", grade, err);
    const message = err instanceof StoreError ? err.message : "This grade's curriculum could not be read.";
    return { ...base, chapters: 0, lessons: [], error: message };
  }
}

export async function GET() {
  const { errorResponse } = await requireAdminSession();
  if (errorResponse) return errorResponse;

  try {
    const byGrade = await db.studentProfile.groupBy({ by: ["grade"], _count: { _all: true } });
    const students = new Map(byGrade.map((g) => [g.grade, g._count._all]));
    const grades = await Promise.all(STUDENT_GRADE_IDS.map((g) => readGrade(g, students.get(g) ?? 0)));

    return NextResponse.json<AuthResponse<AdminCurriculumGrade[]>>(
      { success: true, message: "OK", data: grades.filter((g): g is AdminCurriculumGrade => g !== null) },
      { status: 200, headers: { "Cache-Control": "no-store" } }
    );
  } catch (err) {
    console.error("[admin/curriculum] failed", err);
    return NextResponse.json<AuthResponse>(
      { success: false, message: "Could not load the curriculum." },
      { status: 500 }
    );
  }
}
