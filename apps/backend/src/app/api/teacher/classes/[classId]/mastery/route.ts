/**
 * GET /api/teacher/classes/[classId]/mastery
 *
 * Topic mastery for the students in one of the caller's own classes.
 *
 * Access: the class must be one the caller owns (requireTeacherSession resolves
 * those). Any other class id — including one that exists but belongs to
 * another teacher — gets the same 404, so ids cannot be probed. ADMIN and
 * SCHOOL accounts pass the role check but see only classes they own.
 *
 * Data minimisation: per-student summaries (scores, bands, counts) only — no
 * individual answers, question ids or email addresses.
 */
import { NextResponse } from "next/server";
import { requireTeacherSession } from "@/lib/teacher/require-teacher-session";
import { db } from "@/lib/db";
import { skillStates } from "@/lib/adaptive/service";
import type { AuthResponse } from "@intellia360/shared/types/auth";

type Params = { params: Promise<{ classId: string }> };

export interface ClassMasteryStudent {
  studentId: string;
  name: string;
  grade: string;
  overallMastery: number | null;
  assessedSkills: number;
  totalResponses: number;
  needsSupport: { skill: string; label: string; score: number }[];
  strengths: { skill: string; label: string; score: number }[];
  lastPracticedAt: string | null;
}

export interface ClassMasterySkill {
  skill: string;
  label: string;
  assessedStudents: number;
  averageScore: number | null;
  needsSupportCount: number;
}

export interface ClassMasteryResponse {
  classId: string;
  className: string;
  grade: string;
  students: ClassMasteryStudent[];
  skills: ClassMasterySkill[];
}

export async function GET(_request: Request, { params }: Params) {
  const { session, errorResponse } = await requireTeacherSession();
  if (errorResponse) return errorResponse;

  const { classId } = await params;
  if (!classId || classId.length > 64 || !session.classIds.includes(classId)) {
    return NextResponse.json<AuthResponse>({ success: false, message: "Class not found" }, { status: 404 });
  }

  try {
    const group = await db.classGroup.findUnique({
      where: { id: classId },
      select: {
        id: true,
        className: true,
        grade: true,
        students: {
          select: { userId: true, grade: true, user: { select: { name: true, deletedAt: true } } },
        },
      },
    });
    if (!group) {
      return NextResponse.json<AuthResponse>({ success: false, message: "Class not found" }, { status: 404 });
    }

    const students = group.students.filter((s) => !s.user.deletedAt);
    const rows = students.length
      ? await db.skillMastery.findMany({
          where: { userId: { in: students.map((s) => s.userId) } },
          select: {
            id: true,
            userId: true,
            grade: true,
            skill: true,
            attempts: true,
            correct: true,
            recent: true,
            difficultyLevel: true,
            lastPracticedAt: true,
            version: true,
          },
        })
      : [];

    const now = new Date();
    const perSkill = new Map<string, { label: string; scores: number[]; needsSupport: number }>();

    const studentViews: ClassMasteryStudent[] = students.map((s) => {
      // Each student's mastery for the grade on their own profile.
      const own = rows.filter((r) => r.userId === s.userId && r.grade === s.grade);
      const states = skillStates(s.grade, own, now);
      const assessed = states.filter((st) => st.mastery.score !== null);
      const weight = assessed.reduce((sum, st) => sum + st.mastery.evidenceCount, 0);

      for (const st of assessed) {
        const agg = perSkill.get(st.skill) ?? { label: st.label, scores: [], needsSupport: 0 };
        agg.scores.push(st.mastery.score!);
        if (st.mastery.band === "foundational") agg.needsSupport++;
        perSkill.set(st.skill, agg);
      }

      const last = own.reduce<Date | null>(
        (max, r) => (r.lastPracticedAt && (!max || r.lastPracticedAt > max) ? r.lastPracticedAt : max),
        null
      );
      const ref = (st: (typeof assessed)[number]) => ({ skill: st.skill, label: st.label, score: st.mastery.score! });

      return {
        studentId: s.userId,
        name: s.user.name,
        grade: s.grade,
        overallMastery:
          weight > 0
            ? Math.round(assessed.reduce((sum, st) => sum + st.mastery.score! * st.mastery.evidenceCount, 0) / weight)
            : null,
        assessedSkills: assessed.length,
        totalResponses: states.reduce((sum, st) => sum + st.mastery.evidenceCount, 0),
        needsSupport: assessed
          .filter((st) => st.mastery.band === "foundational" || st.mastery.band === "developing")
          .sort((a, b) => a.mastery.score! - b.mastery.score!)
          .map(ref),
        strengths: assessed
          .filter((st) => st.mastery.band === "proficient")
          .sort((a, b) => b.mastery.score! - a.mastery.score!)
          .map(ref),
        lastPracticedAt: last ? last.toISOString() : null,
      };
    });

    const skills: ClassMasterySkill[] = [...perSkill]
      .map(([skill, agg]) => ({
        skill,
        label: agg.label,
        assessedStudents: agg.scores.length,
        averageScore: Math.round(agg.scores.reduce((a, v) => a + v, 0) / agg.scores.length),
        needsSupportCount: agg.needsSupport,
      }))
      .sort((a, b) => (a.averageScore ?? 0) - (b.averageScore ?? 0));

    return NextResponse.json<AuthResponse<ClassMasteryResponse>>(
      {
        success: true,
        message: "OK",
        data: { classId: group.id, className: group.className, grade: group.grade, students: studentViews, skills },
      },
      { status: 200, headers: { "Cache-Control": "no-store" } }
    );
  } catch (err) {
    console.error("[teacher/classes/mastery]", err);
    return NextResponse.json<AuthResponse>(
      { success: false, message: "Class mastery is unavailable right now." },
      { status: 500 }
    );
  }
}
