/**
 * What an editor saves, students see: the real editor routes write, the real
 * student routes read. Runs against a temporary copy of src/data/grades (the
 * store resolves paths from process.cwd()) and the in-memory fake database,
 * so the repository's curriculum files are never touched.
 */
import { NextRequest } from "next/server";
import { afterAll, beforeEach, describe, expect, it, vi } from "vitest";

const h = await vi.hoisted(async () => {
  const fs = await import("node:fs");
  const os = await import("node:os");
  const path = await import("node:path");
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "intellia-store-"));
  const realCwd = process.cwd();
  const originalCwd = process.cwd;
  // Point the curriculum store (and every student route) at the copy; the
  // store reads it once, when its module loads.
  process.cwd = () => tmp;

  /** Puts process.cwd back and removes the copy. */
  function restore() {
    process.cwd = originalCwd;
    fs.rmSync(tmp, { recursive: true, force: true });
  }

  const state: { current: { db: Record<string, unknown> } | null } = { current: null };
  const db = new Proxy({}, { get: (_t, prop) => (state.current!.db as Record<string | symbol, unknown>)[prop] });

  /** A fresh copy of the shipped grades, before each test. */
  function resetStore() {
    const target = path.join(tmp, "src", "data", "grades");
    fs.rmSync(target, { recursive: true, force: true });
    fs.mkdirSync(target, { recursive: true });
    for (const grade of ["grade1", "grade6"]) {
      fs.cpSync(path.join(realCwd, "src", "data", "grades", grade), path.join(target, grade), { recursive: true });
    }
  }

  return { tmp, state, db, resetStore, restore, getSession: vi.fn() };
});

vi.mock("@/lib/auth/session", () => ({ getSession: h.getSession }));
vi.mock("@/lib/db", () => ({ db: h.db }));

import { createFakeDb } from "@/lib/adaptive/test-support/fake-db";
import { POST as createLesson } from "@/app/api/editor/lessons/[gradeId]/route";
import {
  DELETE as deleteLesson,
  GET as getLesson,
  PUT as saveLesson,
} from "@/app/api/editor/lessons/[gradeId]/[lessonId]/route";
import { GET as getCurriculumAsEditor, PUT as saveCurriculum } from "@/app/api/editor/curriculum/[gradeId]/route";
import { GET as studentCurriculum } from "@/app/api/student/curriculum/route";
import { GET as studentResources } from "@/app/api/student/lesson-resources/route";

type Json = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

let fake: ReturnType<typeof createFakeDb>;

function req(path: string, method = "GET", body?: unknown) {
  return new NextRequest(`http://localhost${path}`, {
    method,
    body: body === undefined ? undefined : JSON.stringify(body),
    headers: { "content-type": "application/json" },
  });
}

const params = <T extends object>(p: T) => ({ params: Promise.resolve(p) });

function as(role: "EDITOR" | "STUDENT" | null) {
  h.getSession.mockResolvedValue(role ? { sub: `user-${role}`, role, name: role, email: `${role}@x.test` } : null);
}

async function curriculumForStudent(grade = "grade1"): Promise<Json> {
  as("STUDENT");
  const res = await studentCurriculum(req(`/api/student/curriculum?grade=${grade}`));
  expect(res.status).toBe(200);
  return (await res.json()).data;
}

async function resourcesForStudent(lessonId: string, grade = "grade1"): Promise<Json> {
  as("STUDENT");
  const res = await studentResources(req(`/api/student/lesson-resources?lessonId=${lessonId}&grade=${grade}`));
  return (await res.json()).data;
}

async function lessonAsEditor(lessonId: string, grade = "grade1"): Promise<Json> {
  as("EDITOR");
  return (await (await getLesson(req(`/api/editor/lessons/${grade}/${lessonId}`), params({ gradeId: grade, lessonId }))).json()).data;
}

async function putLesson(lessonId: string, lesson: Json, grade = "grade1") {
  as("EDITOR");
  const res = await saveLesson(req(`/api/editor/lessons/${grade}/${lessonId}`, "PUT", lesson), params({ gradeId: grade, lessonId }));
  return { status: res.status, body: await res.json() };
}

const topics = (doc: Json) => doc.chapters.flatMap((c: Json) => c.topics as Json[]);
const topicFor = (doc: Json, id: string) => topics(doc).find((t: Json) => t.id === id || t.lessonId === id);

afterAll(() => h.restore());

beforeEach(() => {
  h.resetStore();
  fake = createFakeDb();
  h.state.current = fake as unknown as { db: Record<string, unknown> };
  h.getSession.mockReset();
  vi.spyOn(console, "error").mockImplementation(() => {});
});

describe("a lesson created in the editor", () => {
  it("shows up in the student's course list and opens on the lesson screen", async () => {
    as("EDITOR");
    const res = await createLesson(
      req("/api/editor/lessons/grade1", "POST", {
        id: "triangle",
        title: "Triangle",
        chapterId: "chap_6",
        estimatedMinutes: 12,
        architectureUrl: "https://triangle-shapes.vercel.app/",
        videoUrl: "https://www.youtube.com/watch?v=abc123XYZ00",
      }),
      params({ gradeId: "grade1" })
    );
    expect(res.status).toBe(201);
    expect((await res.json()).message).toContain("students' course list");

    const doc = await curriculumForStudent();
    const geometry = doc.chapters.find((c: Json) => c.id === "chap_6");
    expect(geometry.topics.at(-1)).toMatchObject({ id: "triangle", title: "Triangle", estimatedTime: "12 mins", status: "active" });
    expect(geometry.topicsCount).toBe(geometry.topics.length);

    const resources = await resourcesForStudent("triangle");
    expect(resources).toMatchObject({
      found: true,
      title: "Triangle",
      architectureUrl: "https://triangle-shapes.vercel.app/",
      video: { videos: [expect.objectContaining({ videoId: "abc123XYZ00" })] },
    });
    // The lesson test knows the new lesson's topic and chapter.
    expect(resources.test).toMatchObject({ available: true, covers: ["2D shapes"] });
  });

  it("goes again when the lesson is deleted", async () => {
    as("EDITOR");
    await createLesson(req("/api/editor/lessons/grade1", "POST", { id: "triangle", title: "Triangle", chapterId: "chap_6" }), params({ gradeId: "grade1" }));
    const res = await deleteLesson(req("/api/editor/lessons/grade1/triangle", "DELETE"), params({ gradeId: "grade1", lessonId: "triangle" }));
    expect((await res.json()).message).toContain("removed from the students' course list");
    expect(topicFor(await curriculumForStudent(), "triangle")).toBeUndefined();
  });

  it("starts a chapter in a grade that has none yet", async () => {
    as("EDITOR");
    await createLesson(
      req("/api/editor/lessons/grade6", "POST", { id: "integers", title: "Integers", chapterId: "chap_1", chapterTitle: "Integers" }),
      params({ gradeId: "grade6" })
    );
    const doc = await curriculumForStudent("grade6");
    expect(doc.chapters).toEqual([expect.objectContaining({ id: "chap_1", title: "Integers", topics: [expect.objectContaining({ id: "integers" })] })]);
  });
});

describe("editing an existing lesson", () => {
  it("changes what students see: title, time and lock", async () => {
    const lesson = await lessonAsEditor("counting-up-to-100");
    const saved = await putLesson("counting-up-to-100", { ...lesson, title: "Counting to 100", estimatedMinutes: 25, locked: true });
    expect(saved.status).toBe(200);
    expect(saved.body.message).toContain("Students' course list updated");

    const topic = topicFor(await curriculumForStudent(), "counting-up-to-100");
    expect(topic).toMatchObject({
      id: "counting-numbers-up-to-100",
      lessonId: "counting-up-to-100",
      title: "Counting to 100",
      estimatedTime: "25 mins",
      status: "locked",
    });
    expect((await resourcesForStudent("counting-numbers-up-to-100")).title).toBe("Counting to 100");
  });

  it("keeps one topic through a second rename", async () => {
    const lesson = await lessonAsEditor("counting-up-to-100");
    await putLesson("counting-up-to-100", { ...lesson, title: "Counting to 100" });
    await putLesson("counting-up-to-100", { ...lesson, title: "Count to a hundred" });

    const doc = await curriculumForStudent();
    const matches = topics(doc).filter((t: Json) => t.id === "counting-numbers-up-to-100" || t.lessonId === "counting-up-to-100");
    expect(matches).toEqual([expect.objectContaining({ title: "Count to a hundred" })]);
    // The lesson screen still finds the lesson file's modules.
    expect((await resourcesForStudent("counting-numbers-up-to-100")).architectureUrl).toBe("https://number-counting-gamma.vercel.app/");
  });

  it("leaves the curriculum alone when only a module link changed", async () => {
    const before = topicFor(await curriculumForStudent(), "counting-numbers-up-to-100");
    const lesson = await lessonAsEditor("counting-up-to-100");
    await putLesson("counting-up-to-100", {
      ...lesson,
      modules: { ...lesson.modules, videoLesson: { enabled: true, url: "https://www.youtube.com/watch?v=newVideo123" } },
    });

    const after = topicFor(await curriculumForStudent(), "counting-numbers-up-to-100");
    // The seed's 20 minutes were never edited, so the curriculum keeps its own time.
    expect(after.estimatedTime).toBe(before.estimatedTime);
    expect(after.title).toBe(before.title);
    expect(after.actionCards.video).toBe("https://www.youtube.com/watch?v=newVideo123");
    expect((await resourcesForStudent("counting-numbers-up-to-100")).video.videos[0].videoId).toBe("newVideo123");
  });

  it("keeps the curriculum's topic when its lesson file is deleted", async () => {
    as("EDITOR");
    await deleteLesson(req("/api/editor/lessons/grade1/counting-up-to-100", "DELETE"), params({ gradeId: "grade1", lessonId: "counting-up-to-100" }));
    expect(topicFor(await curriculumForStudent(), "counting-numbers-up-to-100")).toBeDefined();
  });

  it("mirrors the updated curriculum, so a deploy carries it over", async () => {
    const lesson = await lessonAsEditor("counting-up-to-100");
    await putLesson("counting-up-to-100", { ...lesson, title: "Counting to 100" });
    const mirrored = fake.table("curriculumDocument").find((d) => d.path === "grade1/curriculum.json")!;
    expect(topicFor(mirrored.content as Json, "counting-up-to-100").title).toBe("Counting to 100");
  });
});

describe("the curriculum editor", () => {
  it("reaches students on their next page load", async () => {
    as("EDITOR");
    const doc = (await (await getCurriculumAsEditor(req("/api/editor/curriculum/grade1"), params({ gradeId: "grade1" }))).json()).data;
    doc.chapters[0].title = "Numbers to 100";
    doc.chapters[0].topics[1].title = "Reading and writing numbers to 100";
    const res = await saveCurriculum(req("/api/editor/curriculum/grade1", "PUT", doc), params({ gradeId: "grade1" }));
    expect(res.status).toBe(200);

    const seen = await curriculumForStudent();
    expect(seen.chapters[0].title).toBe("Numbers to 100");
    expect(seen.chapters[0].topics[1].title).toBe("Reading and writing numbers to 100");
  });
});

describe("GET /api/student/curriculum", () => {
  it("needs a signed-in student", async () => {
    as(null);
    expect((await studentCurriculum(req("/api/student/curriculum?grade=grade1"))).status).toBe(401);
  });

  it("rejects a bad grade and reports a missing one", async () => {
    as("STUDENT");
    expect((await studentCurriculum(req("/api/student/curriculum?grade=../etc"))).status).toBe(400);
    expect((await studentCurriculum(req("/api/student/curriculum?grade=grade42"))).status).toBe(404);
  });

  it("is never cached", async () => {
    as("STUDENT");
    const res = await studentCurriculum(req("/api/student/curriculum?grade=grade1"));
    expect(res.headers.get("cache-control")).toBe("no-store");
  });
});
