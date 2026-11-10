/**
 * POST /api/editor/lessons/[gradeId]/merge-duplicates  — fold duplicate lessons
 * into the lessons they repeat
 *
 * The list route flags duplicates (`duplicateOf`); this clears them through the
 * same store and audit trail as any other save. Which lessons merge, and how,
 * is src/lib/content/lesson-catalog.ts. Safe to repeat: a grade with nothing
 * left to merge is a no-op.
 */
import { NextRequest, NextResponse } from "next/server";
import { requireEditorSession } from "@/lib/editor/require-editor-session";
import { assertGradeId, UnsafePathError } from "@/lib/content/curriculum-store";
import { LessonStoreError } from "@/lib/content/lesson-store";
import { mergeDuplicateLessons } from "@/lib/content/lesson-catalog";
import type { AuthResponse } from "@intellia360/shared/types/auth";

function fail(message: string, status: number) {
  return NextResponse.json<AuthResponse>({ success: false, message }, { status });
}

export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ gradeId: string }> }
) {
  const { session, errorResponse } = await requireEditorSession();
  if (errorResponse) return errorResponse;

  try {
    const gradeId = assertGradeId((await params).gradeId);
    const merged = await mergeDuplicateLessons(
      gradeId,
      { userId: session.userId, email: session.email, role: session.role },
      request
    );

    const removed = merged.reduce((sum, m) => sum + m.removed.length, 0);
    return NextResponse.json<AuthResponse<typeof merged>>(
      {
        success: true,
        message: removed
          ? `Merged ${removed} duplicate lesson${removed === 1 ? "" : "s"}. Students now see each lesson once.`
          : "No duplicate lessons to merge.",
        data: merged,
      },
      { status: 200 }
    );
  } catch (err) {
    if (err instanceof UnsafePathError) return fail(err.message, 400);
    if (err instanceof LessonStoreError) return fail(err.message, err.status);
    console.error("[editor/lessons/merge-duplicates] unexpected error", err);
    return fail("Unexpected server error while merging lessons.", 500);
  }
}
