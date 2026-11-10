import { describe, expect, it } from "vitest";
import {
  adoptSavedChapterTitles,
  describeCurriculumUpdate,
  isPlaceholderChapterTitle,
  LESSON_EDITOR_SOURCE,
  placeNewLesson,
  removeLessonFromCurriculum,
  syncLessonIntoCurriculum,
} from "@/lib/content/lesson-curriculum";

type Json = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

function curriculum(): Json {
  return {
    activeTopic: null,
    standaloneTopics: [],
    chapters: [
      {
        id: "chap_1",
        chapterNumber: 1,
        title: "Numbers and Counting",
        topicsCount: 2,
        topics: [
          {
            id: "counting-numbers-up-to-100",
            title: "Counting numbers up to 100",
            status: "active",
            estimatedTime: "13 mins",
            vercelLink: "https://number-counting-gamma.vercel.app/",
            heroSlide: { title: "Counting numbers up to 100", subtitle: "Learn all about counting!" },
            actionCards: { architecture: "https://number-counting-gamma.vercel.app/", video: "", edunotes: "/student/lesson/edunotes", practice: "https://old.example/quiz" },
            aiContext: "The student is currently learning about Counting numbers up to 100.",
          },
          { id: "number-patterns", title: "Number patterns", status: "active", estimatedTime: "15 mins" },
        ],
      },
      { id: "chap_2", chapterNumber: 2, title: "Addition", topicsCount: 0, topics: [] },
    ],
  };
}

/** A seeded lesson file whose id differs from its curriculum topic, like counting-up-to-100.json. */
function seededLesson(overrides: Json = {}): Json {
  return {
    id: "counting-up-to-100",
    title: "Counting numbers up to 100",
    description: "Learn to count numbers from 1 to 100 through engaging activities.",
    chapterId: "chap_1",
    chapterTitle: "Numbers And Counting",
    estimatedMinutes: 20,
    locked: false,
    heroVisualizer: "numbers-to-1000",
    modules: {
      architectureModule: { enabled: true, url: "https://number-counting-gamma.vercel.app/" },
      videoLesson: { enabled: true, url: "/student/lesson/video" },
      practiceModule: { enabled: true, url: "/student/quiz/practice-1" },
      eduNotes: { enabled: true, url: "/student/lesson/edunotes" },
    },
    ...overrides,
  };
}

const topicOf = (doc: Json, id: string) =>
  doc.chapters.flatMap((c: Json) => c.topics).find((t: Json) => t.id === id || t.lessonId === id);

describe("a new lesson", () => {
  it("becomes a topic in its chapter, with everything students see", () => {
    const lesson = {
      id: "comparing-big-numbers",
      title: "Comparing big numbers",
      description: "Which is bigger?",
      chapterId: "chap_1",
      estimatedMinutes: 25,
      locked: false,
      heroVisualizer: "place-value",
      modules: {
        architectureModule: { enabled: true, url: "https://compare.vercel.app/" },
        videoLesson: { enabled: true, url: "https://www.youtube.com/watch?v=abc123XYZ00" },
        practiceModule: { enabled: false, url: "" },
        eduNotes: { enabled: true, url: "/student/lesson/edunotes" },
      },
    };
    const sync = syncLessonIntoCurriculum(curriculum(), "comparing-big-numbers", lesson, null)!;

    expect(sync.change).toBe("created");
    const chapter = (sync.curriculum as Json).chapters[0];
    expect(chapter.topicsCount).toBe(3);
    expect(chapter.topics[2]).toMatchObject({
      id: "comparing-big-numbers",
      title: "Comparing big numbers",
      status: "active",
      estimatedTime: "25 mins",
      vercelLink: "https://compare.vercel.app/",
      heroSlide: { title: "Comparing big numbers", subtitle: "Which is bigger?", visualizerKey: "place-value" },
      // Placeholder student screens and disabled modules are not links.
      actionCards: { architecture: "https://compare.vercel.app/", video: "https://www.youtube.com/watch?v=abc123XYZ00", edunotes: "", practice: "" },
      source: LESSON_EDITOR_SOURCE,
    });
  });

  it("starts locked when the editor locked it", () => {
    const sync = syncLessonIntoCurriculum(curriculum(), "secret", { title: "Secret", chapterId: "chap_2", locked: true }, null)!;
    expect(topicOf(sync.curriculum, "secret").status).toBe("locked");
  });

  it("opens a chapter when the grade has none to match", () => {
    const empty = { chapters: [] };
    const sync = syncLessonIntoCurriculum(empty, "algebra-intro", { title: "Algebra", chapterId: "chap_9", chapterTitle: "Algebra" }, null)!;
    expect((sync.curriculum as Json).chapters).toEqual([
      expect.objectContaining({ id: "chap_9", chapterNumber: 1, title: "Algebra", topicsCount: 1 }),
    ]);
  });

  it("matches a chapter by title, ignoring the 'Chapter N :' prefix", () => {
    const doc = curriculum();
    doc.chapters[1].title = "Chapter 2 : Addition";
    const sync = syncLessonIntoCurriculum(doc, "adding-tens", { title: "Adding tens", chapterId: "x", chapterTitle: "Addition" }, null)!;
    expect((sync.curriculum as Json).chapters[1].topics[0].id).toBe("adding-tens");
  });

  it("does not take over an existing topic that only shares its title", () => {
    const sync = syncLessonIntoCurriculum(curriculum(), "number-patterns-2", { title: "Number patterns", chapterId: "chap_1" }, null)!;
    expect(sync.change).toBe("created");
    expect((sync.curriculum as Json).chapters[0].topics).toHaveLength(3);
    expect(topicOf(sync.curriculum, "number-patterns").lessonId).toBeUndefined();
  });
});

describe("saving an existing lesson", () => {
  it("copies only what the editor changed", () => {
    const previous = seededLesson();
    const saved = seededLesson({ title: "Counting to 100", estimatedMinutes: 20, locked: true });
    const sync = syncLessonIntoCurriculum(curriculum(), "counting-up-to-100", saved, previous)!;
    const topic = topicOf(sync.curriculum, "counting-up-to-100");

    expect(sync.change).toBe("updated");
    expect(topic).toMatchObject({
      id: "counting-numbers-up-to-100",
      lessonId: "counting-up-to-100",
      title: "Counting to 100",
      status: "locked",
      // The seed's 20 minutes were not touched, so the curriculum's 13 stays.
      estimatedTime: "13 mins",
      aiContext: "The student is currently learning about Counting to 100.",
    });
    expect(topic.heroSlide.title).toBe("Counting to 100");
    // Description untouched too.
    expect(topic.heroSlide.subtitle).toBe("Learn all about counting!");
  });

  it("keeps the link after a rename, through the topic's lessonId", () => {
    const first = syncLessonIntoCurriculum(curriculum(), "counting-up-to-100", seededLesson({ title: "Counting to 100" }), seededLesson())!;
    const second = syncLessonIntoCurriculum(
      first.curriculum,
      "counting-up-to-100",
      seededLesson({ title: "Count to a hundred" }),
      seededLesson({ title: "Counting to 100" })
    )!;
    expect(second.change).toBe("updated");
    expect((second.curriculum as Json).chapters[0].topics).toHaveLength(2);
    expect(topicOf(second.curriculum, "counting-up-to-100").title).toBe("Count to a hundred");
  });

  it("copies changed module links, but not placeholders or switched-off modules", () => {
    const previous = seededLesson();
    const saved = seededLesson({
      modules: {
        ...previous.modules,
        videoLesson: { enabled: true, url: "https://www.youtube.com/watch?v=newVideo123" },
        practiceModule: { enabled: true, url: "/student/quiz/test-counting-numbers-up-to-100" },
        eduNotes: { enabled: false, url: "" },
      },
    });
    const topic = topicOf(syncLessonIntoCurriculum(curriculum(), "counting-up-to-100", saved, previous)!.curriculum, "counting-up-to-100");
    expect(topic.actionCards).toEqual({
      architecture: "https://number-counting-gamma.vercel.app/",
      video: "https://www.youtube.com/watch?v=newVideo123",
      edunotes: "/student/lesson/edunotes",
      practice: "/student/quiz/test-counting-numbers-up-to-100",
    });
  });

  it("unlocks a topic the editor unlocks", () => {
    const doc = curriculum();
    doc.chapters[0].topics[1].status = "locked";
    const lesson = { id: "number-patterns", title: "Number patterns", chapterId: "chap_1", locked: false };
    const sync = syncLessonIntoCurriculum(doc, "number-patterns", lesson, { ...lesson, locked: true })!;
    expect(topicOf(sync.curriculum, "number-patterns").status).toBe("active");
  });

  it("moves the topic when the editor moves the lesson to another chapter", () => {
    const lesson = { id: "number-patterns", title: "Number patterns", chapterId: "chap_2" };
    const sync = syncLessonIntoCurriculum(curriculum(), "number-patterns", lesson, { ...lesson, chapterId: "chap_1" })!;
    expect((sync.curriculum as Json).chapters[0]).toMatchObject({ topicsCount: 1 });
    expect((sync.curriculum as Json).chapters[1]).toMatchObject({ topicsCount: 1, topics: [expect.objectContaining({ id: "number-patterns" })] });
  });

  it("reports no change when nothing students see changed", () => {
    const lesson = seededLesson();
    const doc = syncLessonIntoCurriculum(curriculum(), "counting-up-to-100", lesson, lesson)!.curriculum;
    expect(syncLessonIntoCurriculum(doc, "counting-up-to-100", lesson, lesson)!.change).toBe("unchanged");
  });

  it("never mutates the curriculum it was given", () => {
    const doc = curriculum();
    const copy = structuredClone(doc);
    syncLessonIntoCurriculum(doc, "counting-up-to-100", seededLesson({ title: "X" }), seededLesson());
    syncLessonIntoCurriculum(doc, "brand-new", { title: "New", chapterId: "chap_1" }, null);
    expect(doc).toEqual(copy);
  });

  it("ignores a curriculum that is not an object", () => {
    expect(syncLessonIntoCurriculum(null, "a", { title: "A" }, null)).toBeNull();
    expect(syncLessonIntoCurriculum([], "a", { title: "A" }, null)).toBeNull();
  });
});

describe("chapter titles", () => {
  const chapterOf = (doc: Json, id: string) => doc.chapters.find((c: Json) => c.id === id);

  it("knows a placeholder from a real chapter name", () => {
    for (const title of ["", "  ", "Chapter 1", "chapter 12", "Chapter 3 :"]) expect(isPlaceholderChapterTitle(title)).toBe(true);
    for (const title of ["Fractions", "Chapter 1 : Numbers to 200", "Chapter One"]) expect(isPlaceholderChapterTitle(title)).toBe(false);
  });

  it("puts a new lesson with no chapter title under its chapter's own title", () => {
    const sync = syncLessonIntoCurriculum(curriculum(), "adding-ones", { title: "Adding ones", chapterId: "chap_2", chapterTitle: "" }, null)!;
    expect(chapterOf(sync.curriculum, "chap_2").title).toBe("Addition");
    expect(sync.chapter).toEqual({ id: "chap_2", title: "Addition" });
    expect(sync.renamed).toBeNull();
  });

  it("names a new chapter after its own number when no title was given, never 'Chapter 1'", () => {
    const sync = syncLessonIntoCurriculum(curriculum(), "shapes", { title: "Shapes", chapterId: "chap_7", chapterTitle: "Chapter 1" }, null)!;
    expect(chapterOf(sync.curriculum, "chap_7")).toMatchObject({ chapterNumber: 3, title: "Chapter 3" });
    expect(placeNewLesson(curriculum(), "shapes", { title: "Shapes", chapterId: "chap_7" })).toEqual({ id: "chap_7", title: "Chapter 3" });
  });

  it("gives a new chapter the title the editor typed", () => {
    const placed = placeNewLesson(curriculum(), "halves", { title: "Halves", chapterId: "chap_3", chapterTitle: "Fractions" });
    expect(placed).toEqual({ id: "chap_3", title: "Fractions" });
  });

  it("renames the chapter when the editor changes a lesson's chapter title", () => {
    const previous = seededLesson({ chapterTitle: "Numbers and Counting" });
    const sync = syncLessonIntoCurriculum(curriculum(), "counting-up-to-100", { ...previous, chapterTitle: "Counting" }, previous)!;
    expect(sync.change).toBe("updated");
    expect(chapterOf(sync.curriculum, "chap_1").title).toBe("Counting");
    expect(sync.renamed).toEqual({ chapterId: "chap_1", from: "Numbers and Counting", to: "Counting" });
    // Every lesson in the chapter is under the new title; none moved.
    expect(chapterOf(sync.curriculum, "chap_1").topics).toHaveLength(2);
  });

  it("leaves the chapter alone when a lesson's stale copy of its title was not touched", () => {
    // The seed says "Numbers And Counting"; the curriculum says "Numbers and Counting".
    const lesson = seededLesson();
    const sync = syncLessonIntoCurriculum(curriculum(), "counting-up-to-100", lesson, lesson)!;
    expect(chapterOf(sync.curriculum, "chap_1").title).toBe("Numbers and Counting");
    expect(sync.renamed).toBeNull();
  });

  it("fills a placeholder chapter with the title the lesson was saved with", () => {
    const doc = curriculum();
    doc.chapters[1] = { ...doc.chapters[1], title: "Chapter 1", topics: [{ id: "adding", title: "Adding", status: "active" }], topicsCount: 1 };
    const lesson = { id: "adding", title: "Adding", chapterId: "chap_2", chapterTitle: "Addition within 20" };
    const sync = syncLessonIntoCurriculum(doc, "adding", lesson, lesson)!;
    expect(chapterOf(sync.curriculum, "chap_2").title).toBe("Addition within 20");
  });

  it("opens the chapter a lesson is moved to when the grade does not have it yet", () => {
    const previous = { id: "number-patterns", title: "Number patterns", chapterId: "chap_1", chapterTitle: "Numbers and Counting" };
    const sync = syncLessonIntoCurriculum(curriculum(), "number-patterns", { ...previous, chapterId: "chap_5", chapterTitle: "Patterns" }, previous)!;
    expect(chapterOf(sync.curriculum, "chap_5")).toMatchObject({ title: "Patterns", topicsCount: 1, topics: [expect.objectContaining({ id: "number-patterns" })] });
    expect(chapterOf(sync.curriculum, "chap_1").topicsCount).toBe(1);
    // The old chapter keeps its name.
    expect(chapterOf(sync.curriculum, "chap_1").title).toBe("Numbers and Counting");
  });

  it("does not carry the old chapter's title into the one a lesson moves to", () => {
    const doc = curriculum();
    doc.chapters[1].title = "Chapter 2";
    const previous = { id: "number-patterns", title: "Number patterns", chapterId: "chap_1", chapterTitle: "Numbers and Counting" };
    const sync = syncLessonIntoCurriculum(doc, "number-patterns", { ...previous, chapterId: "chap_2" }, previous)!;
    expect(chapterOf(sync.curriculum, "chap_2")).toMatchObject({ title: "Chapter 2", topicsCount: 1 });
    expect(chapterOf(sync.curriculum, "chap_1").title).toBe("Numbers and Counting");
  });

  it("tells the editor which chapter titles students now see", () => {
    expect(describeCurriculumUpdate({ change: "updated", renamedChapters: [{ chapterId: "chap_2", from: "Chapter 1", to: "Fractions" }] })).toBe(
      'Students\' course list updated. Chapter title students now see: "Fractions".'
    );
  });
});

describe("chapters that only show a placeholder", () => {
  /** Live data before this fix: chapters 2 and 3 were opened as "Chapter 1". */
  function placeholderGrade(): Json {
    return {
      chapters: [
        { id: "chap_1", chapterNumber: 1, title: "Integers", topics: [{ id: "a", title: "A" }] },
        { id: "chap_2", chapterNumber: 2, title: "Chapter 1", topics: [{ id: "b", title: "B" }, { id: "c", title: "C" }, { id: "d", title: "D" }] },
        { id: "chap_3", chapterNumber: 3, title: "Chapter 1", topics: [{ id: "e", title: "E" }] },
      ],
    };
  }
  const file = (lessonId: string, chapterId: string, chapterTitle: string) => ({
    lessonId,
    content: { id: lessonId, title: lessonId.toUpperCase(), chapterId, chapterTitle },
  });

  it("take the title most of their lessons were saved with", () => {
    const doc = placeholderGrade();
    const renamed = adoptSavedChapterTitles(doc, [
      file("b", "chap_2", "Fractions"),
      file("c", "chap_2", "Fractions"),
      file("d", "chap_2", "Fraction"),
    ]);
    expect(doc.chapters.map((c: Json) => c.title)).toEqual(["Integers", "Fractions", "Chapter 3"]);
    expect(renamed).toEqual([
      { chapterId: "chap_2", from: "Chapter 1", to: "Fractions" },
      { chapterId: "chap_3", from: "Chapter 1", to: "Chapter 3" },
    ]);
  });

  it("ignore placeholders, other chapters' titles and real chapter names", () => {
    const doc = placeholderGrade();
    adoptSavedChapterTitles(doc, [
      file("a", "chap_1", "Whole numbers"), // chap_1 already has a name
      file("b", "chap_2", "Chapter 1"), // still the old default
      file("e", "chap_9", "Decimals"), // names a different chapter
    ]);
    expect(doc.chapters.map((c: Json) => c.title)).toEqual(["Integers", "Chapter 2", "Chapter 3"]);
  });

  it("leave alone the chapter this save just titled", () => {
    const doc = placeholderGrade();
    adoptSavedChapterTitles(doc, [file("b", "chap_2", "Fractions")], "chap_2");
    expect(doc.chapters[1].title).toBe("Chapter 1");
  });

  it("change nothing in a grade whose chapters are named", () => {
    const doc = curriculum();
    expect(adoptSavedChapterTitles(doc, [{ lessonId: "counting-up-to-100", content: seededLesson() }])).toEqual([]);
    expect(doc).toEqual(curriculum());
  });
});

describe("deleting a lesson", () => {
  it("removes the topic the editor created", () => {
    const created = syncLessonIntoCurriculum(curriculum(), "brand-new", { title: "New", chapterId: "chap_2" }, null)!.curriculum;
    const after = removeLessonFromCurriculum(created, "brand-new")!;
    expect((after as Json).chapters[1]).toMatchObject({ topicsCount: 0, topics: [] });
  });

  it("keeps a topic that was in the curriculum before the lesson file", () => {
    const linked = syncLessonIntoCurriculum(curriculum(), "counting-up-to-100", seededLesson({ title: "Y" }), seededLesson())!.curriculum;
    expect(removeLessonFromCurriculum(linked, "counting-up-to-100")).toBeNull();
  });
});
