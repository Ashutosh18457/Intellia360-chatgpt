/**
 * GET /api/student/curriculum?grade=<gradeId>
 *
 * The grade's curriculum as the editor left it — chapters and topics for the
 * student sidebar, dashboard and Courses page.
 *
 * The student screens used to bundle curriculum.json into the frontend at
 * build time, from the copy in the repository, so nothing saved in the
 * Curriculum or Lesson editor reached students until someone committed the
 * file and redeployed the frontend. This reads it at request time through the
 * curriculum store (the database copy on a read-only host), like every other
 * student content route.
 */
import { NextRequest, NextResponse } from "next/server";
import { requireStudentSession } from "@/lib/student/require-student-session";
import {
  assertGradeId,
  readStoreDocument,
  storePath,
  StoreError,
  UnsafePathError,
} from "@/lib/content/curriculum-store";
import type { AuthResponse } from "@intellia360/shared/types/auth";

function fail(message: string, status: number) {
  return NextResponse.json<AuthResponse>({ success: false, message }, { status });
}

export async function GET(request: NextRequest) {
  const { errorResponse } = await requireStudentSession();
  if (errorResponse) return errorResponse;

  try {
    const grade = assertGradeId(request.nextUrl.searchParams.get("grade") ?? "");
    const curriculum = await readStoreDocument(storePath(grade, "curriculum.json"));
    if (!curriculum || typeof curriculum !== "object") return fail(`No curriculum for ${grade}`, 404);

    return NextResponse.json<AuthResponse<unknown>>(
      { success: true, message: "OK", data: curriculum },
      // Editor saves must show up on the next page load.
      { status: 200, headers: { "Cache-Control": "no-store" } }
    );
  } catch (err) {
    if (err instanceof UnsafePathError) return fail(err.message, 400);
    if (err instanceof StoreError) return fail(err.message, err.status);
    console.error("[student/curriculum]", err);
    return fail("An unexpected error occurred", 500);
  }
}
