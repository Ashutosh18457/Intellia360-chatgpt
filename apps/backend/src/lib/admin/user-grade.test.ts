/**
 * An administrator changes a student's grade from the admin console. It is the
 * same StudentProfile.grade the student's header, Profile page and every
 * student screen read, so the change reaches all of them.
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
  const db = {
    user: {
      findUnique: async ({ where, select }: { where: { id: string }; select?: Row }) =>
        pick(state.users.find((u) => u.id === where.id), select),
      update: async ({ where, data, select }: { where: { id: string }; data: Row; select?: Row }) => {
        const user = state.users.find((u) => u.id === where.id)!;
        Object.assign(user, data);
        return pick(user, select);
      },
    },
    studentProfile: {
      findUnique: async ({ where, select }: { where: { userId: string }; select?: Row }) =>
        pick(state.profiles.find((p) => p.userId === where.userId), select),
      upsert: async ({ where, create, update, select }: { where: { userId: string }; create: Row; update: Row; select?: Row }) => {
        let profile = state.profiles.find((p) => p.userId === where.userId);
        if (profile) Object.assign(profile, update);
        else state.profiles.push((profile = { ...create }));
        return pick(profile, select);
      },
    },
    auditLog: { create: async ({ data }: { data: Row }) => (state.audits.push(data), data) },
  };
  return { state, db, getSession: vi.fn() };
});

vi.mock("@/lib/db", () => ({ db: h.db }));
vi.mock("@/lib/auth/session", () => ({ getSession: h.getSession }));

import { PATCH } from "@/app/api/admin/users/[userId]/route";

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
