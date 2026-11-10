/**
 * GET  /api/editor/lessons/[gradeId]       — list all lessons for a grade
 * POST /api/editor/lessons/[gradeId]       — create a new lesson
 *
 * Storage goes through src/lib/content/lesson-store.ts, so on a read-only host
 * the list includes lessons that exist only in the database mirror and a new
 * lesson is stored there instead of failing on the file write.
 *
 * The list is every lesson in the grade, whether or not it has been saved in
 * the editor yet (src/lib/content/lesson-catalog.ts). A lesson can only be
 * added once: an id or title the grade already has is refused with the lesson
 * to edit instead.
 *
 * A new lesson is also added to the grade's curriculum.json as a topic in the
 * lesson's chapter (src/lib/content/lesson-curriculum.ts) — without that,
 * students had no way to reach it.
 */
import { NextRequest, NextResponse } from "next/server";
import { requireEditorSession } from "@/lib/editor/require-editor-session";
import {
  assertGradeId,
  assertLessonId,
  readStoreDocument,
  storePath,
  UnsafePathError,
} from "@/lib/content/curriculum-store";
import { LessonStoreError, saveLesson } from "@/lib/content/lesson-store";
import {
  describeClash,
  findNewLessonClash,
  listGradeLessons,
  type CatalogLesson,
  type LessonClash,
} from "@/lib/content/lesson-catalog";
import { recordAudit } from "@/lib/audit";
import {
  describeCurriculumUpdate,
  placeNewLesson,
  text,
  updateCurriculumForLesson,
} from "@/lib/content/lesson-curriculum";
import type { AuthResponse } from "@intellia360/shared/types/auth";

function fail(message: string, status: number) {
  return NextResponse.json<AuthResponse>({ success: false, message }, { status });
}

/** Turns anything thrown while handling lessons into a JSON response, never a bare 500. */
function failure(err: unknown) {
  if (err instanceof UnsafePathError) return fail(err.message, 400);
  if (err instanceof LessonStoreError) return fail(err.message, err.status);
  console.error("[editor/lessons] unexpected error", err);
  return fail("Unexpected server error while handling lessons.", 500);
}

export async function GET(
  _request: NextRequest,
  { params }: { params: Promise<{ gradeId: string }> }
) {
  const { errorResponse } = await requireEditorSession();
  if (errorResponse) return errorResponse;

  try {
    const gradeId = assertGradeId((await params).gradeId);
    const lessons = await listGradeLessons(gradeId);

    return NextResponse.json<AuthResponse<CatalogLesson[]>>(
      { success: true, message: lessons.length ? "OK" : "No lessons found", data: lessons },
      { status: 200 }
    );
  } catch (err) {
    return failure(err);
  }
}

export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ gradeId: string }> }
) {
  const { session, errorResponse } = await requireEditorSession();
  if (errorResponse) return errorResponse;

  try {
    const gradeId = assertGradeId((await params).gradeId);

    const body = await request.json().catch(() => ({}));
    const rawId: string = String(body.id ?? "").trim().toLowerCase().replace(/\s+/g, "-");
    if (!rawId) return fail("id is required", 422);

    // The slug becomes a filename, so it gets the same validation as a route param.
    const lessonId = assertLessonId(rawId);
    const ref = { gradeId, lessonId };

    const clash = await findNewLessonClash(ref, body.title ?? lessonId);
    if (clash) {
      return NextResponse.json<AuthResponse<LessonClash>>(
        { success: false, message: describeClash(clash), data: clash },
        { status: 409 }
      );
    }

    const lesson = {
      id:           lessonId,
      title:        body.title ?? lessonId,
      description:  body.description ?? "",
      chapterId:    text(body.chapterId) || "chap_1",
      // Blank keeps the chapter's own title. This used to default to
      // "Chapter 1", which named every new chapter "Chapter 1".
      chapterTitle: text(body.chapterTitle),
      grade:        gradeId,
      estimatedMinutes: body.estimatedMinutes ?? 20,
      completed:    false,
      locked:       body.locked ?? false,
      heroVisualizer: body.heroVisualizer ?? "place-value",
      heroVisualizerData: body.heroVisualizerData ?? { number: 123 },
      // A module is only enabled when it was given a link — an enabled module
      // with no link fails the editor's validation on the first save.
      modules: {
        eduNotes:          { enabled: !!body.eduNotesUrl,     url: body.eduNotesUrl ?? "" },
        architectureModule:{ enabled: !!body.architectureUrl, url: body.architectureUrl ?? "" },
        videoLesson:       { enabled: !!body.videoUrl,        url: body.videoUrl ?? "" },
        practiceModule:    { enabled: !!body.practiceUrl,     url: body.practiceUrl ?? "" },
      },
      previousLesson: null,
      nextLesson:     null,
    };

    // Record the chapter the lesson lands in, exactly as students will see it.
    const placed = placeNewLesson(
      await readStoreDocument(storePath(gradeId, "curriculum.json")).catch(() => null),
      lessonId,
      lesson
    );
    if (placed) {
      lesson.chapterId = placed.id;
      lesson.chapterTitle = placed.title;
    }

    const saved = await saveLesson(ref, lesson, session.userId);

    await recordAudit({
      actor: { userId: session.userId, email: session.email, role: session.role },
      action: "lesson.create",
      entityType: "CurriculumDocument",
      entityId: storePath(gradeId, "lessons", `${lessonId}.json`),
      summary: `Created lesson ${lessonId} (${gradeId})`,
      after: lesson,
      request,
    });

    const curriculum = await updateCurriculumForLesson({
      gradeId,
      lessonId,
      lesson,
      previous: null,
      actor: { userId: session.userId, email: session.email, role: session.role },
      request,
    });
    const note = describeCurriculumUpdate(curriculum);
    const created = saved.storedIn === "file" ? "Lesson created." : "Lesson created in the database.";

    return NextResponse.json<AuthResponse<typeof lesson>>(
      {
        success: true,
        message: note ? `${created} ${note}` : created,
        data: lesson,
      },
      { status: 201 }
    );
  } catch (err) {
    return failure(err);
  }
}
