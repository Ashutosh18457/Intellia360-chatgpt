/**
 * What an administrator sets on a student from the admin console: the grade
 * (the same StudentProfile.grade the student's header, Profile page and every
 * student screen read) and full access, which makes a demo account that uses
 * the whole site and every grade without paying.
 */
import { NextRequest } from "next/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => {
  type Row = Record<string, unknown>;
  const state = {
    users: [] as Row[],
    profiles: [] as Row[],
    audits: [] as Row[],
  };
  const pick = (row: Row | undefined, select?: Record<string, unknown>) =>
    row && select ? Object.fromEntries(Object.keys(select).map((k) => [k, row[k]])) : row ?? null;
  const user = {
    findUnique: async ({ where, select }: { where: { id?: string; email?: string }; select?: Row }) =>
      pick(state.users.find((u) => (where.id ? u.id === where.id : u.email === where.email)), select),
    update: async ({ where, data, select }: { where: { id: string }; data: Row; select?: Row }) => {
      const found = state.users.find((u) => u.id === where.id)!;
      Object.assign(found, data);
      return pick(found, select);
    },
    create: async ({ data, select }: { data: Row; select?: Row }) => {
      const created = { id: `u${state.users.length + 1}`, deletedAt: null, ...data };
      state.users.push(created);
      return pick(created, select);
    },
  };
  const studentProfile = {
    findUnique: async ({ where, select }: { where: { userId: string }; select?: Row }) =>
      pick(state.profiles.find((p) => p.userId === where.userId), select),
    upsert: async ({ where, create, update, select }: { where: { userId: string }; create: Row; update: Row; select?: Row }) => {
      let profile = state.profiles.find((p) => p.userId === where.userId);
      if (profile) Object.assign(profile, update);
      else state.profiles.push((profile = { ...create }));
      return pick(profile, select);
    },
    create: async ({ data }: { data: Row }) => (state.profiles.push({ ...data }), data),
  };
  const db = {
    user,
    studentProfile,
    teacherProfile: { create: async ({ data }: { data: Row }) => data },
    $transaction: async <T>(fn: (tx: { user: typeof user; studentProfile: typeof studentProfile }) => Promise<T>) =>
      fn({ user, studentProfile }),
    auditLog: { create: async ({ data }: { data: Row }) => (state.audits.push(data), data) },
  };
  return { state, db, getSession: vi.fn() };
});

vi.mock("@/lib/db", () => ({ db: h.db }));
vi.mock("@/lib/auth/session", () => ({ getSession: h.getSession }));
vi.mock("@/lib/auth/hash", () => ({ hashPassword: async (p: string) => `hashed:${p}` }));

import { PATCH } from "@/app/api/admin/users/[userId]/route";
import { POST as createUser } from "@/app/api/admin/users/route";

const params = (userId: string) => ({ params: Promise.resolve({ userId }) });
const patch = (userId: string, body: unknown) =>
  PATCH(
    new NextRequest(`http://localhost/api/admin/users/${userId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
      headers: { "content-type": "application/json" },
    }),
    params(userId)
  );

function as(role: "ADMIN" | "STUDENT") {
  h.getSession.mockResolvedValue({ sub: `${role.toLowerCase()}-1`, role, name: role, email: `${role}@x.test` });
}

beforeEach(() => {
  h.state.users = [{ id: "s1", name: "Asha Rao", email: "asha@x.test", role: "STUDENT", deletedAt: null }];
  h.state.profiles = [{ userId: "s1", grade: "grade6", xpPoints: 120 }];
  h.state.audits = [];
  vi.spyOn(console, "error").mockImplementation(() => {});
});

describe("an administrator changing a student's grade", () => {
  it("saves it on the student's profile and keeps their progress", async () => {
    as("ADMIN");
    const res = await patch("s1", { grade: "grade8" });
    expect(res.status).toBe(200);
    expect((await res.json()).data).toMatchObject({ id: "s1", grade: "grade8" });
    expect(h.state.profiles).toEqual([{ userId: "s1", grade: "grade8", xpPoints: 120 }]);
  });

  it("records who moved the student, and from which grade", async () => {
    as("ADMIN");
    await patch("s1", { name: "Asha R.", grade: "Grade 7" });
    const entries = h.state.audits.filter((a) => a.action === "user.grade");
    expect(entries).toHaveLength(1);
    expect(String(entries[0].summary)).toContain("moved from grade6 to grade7");
    expect(h.state.users[0].name).toBe("Asha R.");
  });

  it("gives an account without a profile one in that grade", async () => {
    h.state.profiles = [];
    as("ADMIN");
    expect((await patch("s1", { grade: "grade3" })).status).toBe(200);
    expect(h.state.profiles).toEqual([expect.objectContaining({ userId: "s1", grade: "grade3", xpPoints: 0 })]);
  });

  it("refuses a grade students cannot study", async () => {
    as("ADMIN");
    const res = await patch("s1", { grade: "grade13" });
    expect(res.status).toBe(422);
    expect((await res.json()).errors.grade).toEqual(["Choose a grade from Grade 1 to Grade 12"]);
    expect(h.state.profiles[0].grade).toBe("grade6");
  });

  it("is for administrators only", async () => {
    as("STUDENT");
    expect((await patch("s1", { grade: "grade12" })).status).toBe(403);
    expect(h.state.profiles[0].grade).toBe("grade6");
  });
});

describe("full access (demo) accounts", () => {
  it("an administrator turns full access on and off, and it is recorded", async () => {
    as("ADMIN");
    const on = await patch("s1", { fullAccess: true });
    expect(on.status).toBe(200);
    expect((await on.json()).data).toMatchObject({ fullAccess: true, grade: "grade6" });
    expect(h.state.profiles[0]).toMatchObject({ grade: "grade6", fullAccess: true, xpPoints: 120 });

    await patch("s1", { fullAccess: false });
    expect(h.state.profiles[0].fullAccess).toBe(false);

    const summaries = h.state.audits.filter((a) => a.action === "user.full-access").map((a) => String(a.summary));
    expect(summaries).toEqual([
      expect.stringContaining("gave full access (demo account)"),
      expect.stringContaining("removed full access"),
    ]);
  });

  it("is for administrators only", async () => {
    as("STUDENT");
    expect((await patch("s1", { fullAccess: true })).status).toBe(403);
    expect(h.state.profiles[0].fullAccess).toBeUndefined();
  });

  it("an administrator adds a demo student in a chosen grade, without being signed in as them", async () => {
    as("ADMIN");
    const res = await createUser(
      new NextRequest("http://localhost/api/admin/users", {
        method: "POST",
        body: JSON.stringify({
          name: "Demo Student",
          email: "demo@x.test",
          password: "Demo#Pass1",
          role: "STUDENT",
          grade: "grade9",
          school: "Demo School",
          fullAccess: true,
        }),
        headers: { "content-type": "application/json" },
      })
    );
    expect(res.status).toBe(201);
    expect(res.headers.get("set-cookie")).toBeNull();
    const created = (await res.json()).data;
    expect(created).toMatchObject({ email: "demo@x.test", role: "STUDENT" });
    expect(h.state.profiles.find((p) => p.userId === created.id)).toMatchObject({
      grade: "grade9",
      school: "Demo School",
      fullAccess: true,
    });
  });
});
