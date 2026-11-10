/**
 * A student's grade: one list and one label for every screen, and only real
 * grades reach the profile — from the sign-up form or the Profile page.
 */
import { NextRequest } from "next/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => {
  type Row = Record<string, unknown>;
  const rows: { users: Row[]; profiles: Row[] } = { users: [], profiles: [] };
  const tx = {
    user: {
      create: async ({ data }: { data: Row }) => {
        const user = { id: `user-${rows.users.length + 1}`, createdAt: new Date(), updatedAt: new Date(), ...data };
        rows.users.push(user);
        return user;
      },
    },
    studentProfile: { create: async ({ data }: { data: Row }) => (rows.profiles.push(data), data) },
    teacherProfile: { create: async ({ data }: { data: Row }) => data },
    emailVerificationToken: { create: async ({ data }: { data: Row }) => data },
  };
  const db = {
    user: { findUnique: async ({ where }: { where: { email: string } }) => rows.users.find((u) => u.email === where.email) ?? null },
    $transaction: async <T>(fn: (t: typeof tx) => Promise<T>) => fn(tx),
  };
  return { rows, db };
});

vi.mock("@/lib/db", () => ({ db: h.db }));
vi.mock("@/lib/auth/rate-limit", () => ({
  checkRateLimit: async () => ({ limited: false }),
  rateLimitHeaders: () => ({}),
  getClientIp: () => "127.0.0.1",
}));
vi.mock("@/lib/auth/session", () => ({ setSessionCookie: async () => {}, getSession: async () => null }));
vi.mock("@/lib/auth/jwt", () => ({ signToken: async () => "token" }));
vi.mock("@/lib/auth/hash", () => ({ hashPassword: async (p: string) => `hashed:${p}` }));
vi.mock("@/lib/auth/email", () => ({ sendVerificationEmail: async () => {} }));

import {
  gradeLabel,
  isStudentGrade,
  STUDENT_GRADE_OPTIONS,
  toStudentGrade,
} from "@intellia360/shared/content/grades";
import { StudentGradeSchema } from "@/lib/student/grade";
import { RegisterSchema } from "@/lib/auth/validation";
import { POST as register } from "@/app/api/auth/register/route";

describe("grade ids and labels", () => {
  it("offers Grade 1 to Grade 12, in order", () => {
    expect(STUDENT_GRADE_OPTIONS.map((o) => o.value)).toEqual(Array.from({ length: 12 }, (_, i) => `grade${i + 1}`));
    expect(STUDENT_GRADE_OPTIONS[5]).toEqual({ value: "grade6", label: "Grade 6 Math" });
  });

  it("reads the forms a grade arrives in", () => {
    expect(toStudentGrade("grade6")).toBe("grade6");
    expect(toStudentGrade("Grade 6")).toBe("grade6");
    expect(toStudentGrade(" 12 ")).toBe("grade12");
    expect(toStudentGrade(7)).toBe("grade7");
    for (const bad of ["grade0", "grade13", "Grade Seven", "", null, undefined, "../grade1"]) expect(toStudentGrade(bad)).toBeNull();
  });

  it("labels a grade the same way everywhere", () => {
    expect(gradeLabel("grade7")).toBe("Grade 7 Math");
    expect(gradeLabel("grade7", { subject: false })).toBe("Grade 7");
    expect(gradeLabel("something-else")).toBe("something-else");
    expect(isStudentGrade("grade10")).toBe(true);
    expect(isStudentGrade("Grade 10")).toBe(false);
  });

  it("rejects a grade students cannot study, with a message for the form", () => {
    expect(StudentGradeSchema.parse("Grade 9")).toBe("grade9");
    const result = StudentGradeSchema.safeParse("grade42");
    expect(result.success).toBe(false);
    expect(result.error?.issues[0].message).toBe("Choose a grade from Grade 1 to Grade 12");
  });
});

describe("signing up", () => {
  const form = (extra: Record<string, unknown> = {}) => ({
    name: "Asha Rao",
    email: `asha${Math.random().toString(36).slice(2)}@example.test`,
    password: "Secret#123",
    confirmPassword: "Secret#123",
    requestedRole: "STUDENT",
    agreeToTerms: true,
    ...extra,
  });

  const post = (body: unknown) =>
    register(new NextRequest("http://localhost/api/auth/register", {
      method: "POST",
      body: JSON.stringify(body),
      headers: { "content-type": "application/json" },
    }));

  beforeEach(() => {
    h.rows.users.length = 0;
    h.rows.profiles.length = 0;
  });

  it("keeps the grade picked on the form", async () => {
    const res = await post(form({ grade: "grade6" }));
    expect(res.status).toBe(201);
    expect(h.rows.profiles).toEqual([expect.objectContaining({ grade: "grade6" })]);
  });

  it("refuses a grade that is not on the list, naming the field", async () => {
    const res = await post(form({ grade: "grade13" }));
    expect(res.status).toBe(422);
    expect((await res.json()).errors.grade).toEqual(["Choose a grade from Grade 1 to Grade 12"]);
    expect(h.rows.profiles).toEqual([]);
  });

  it("still works for a sign-up page without the field", async () => {
    expect((await post(form())).status).toBe(201);
    expect((await post(form({ grade: "" }))).status).toBe(201);
    expect(h.rows.profiles.map((p) => p.grade)).toEqual(["grade1", "grade1"]);
  });

  it("validates the grade in the schema too", () => {
    const parsed = RegisterSchema.parse(form({ grade: "Grade 4" }));
    expect(parsed.grade).toBe("grade4");
  });
});
