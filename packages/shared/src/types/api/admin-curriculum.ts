/**
 * GET /api/admin/curriculum: the curriculum the Lesson editor manages, as the
 * admin Courses and Content Library pages show it. Read-only; changes are made
 * in the editor.
 */

/** A lesson module students open from the lesson screen. */
export type LessonModuleKey = "eduNotes" | "architectureModule" | "videoLesson" | "practiceModule";

export interface AdminLessonModule {
  key: LessonModuleKey;
  /**
   * Where it opens: an https link, or a /student/… path when the module uses
   * the curated library (the video or EduNotes registry) instead of a link.
   */
  url: string;
}

export interface AdminCurriculumLesson {
  /** The id the Lesson editor opens it by. */
  id: string;
  title: string;
  chapterId: string;
  chapterTitle: string;
  /** Locked lessons are not open to students yet. */
  locked: boolean;
  /** The modules switched on with somewhere to open. */
  modules: AdminLessonModule[];
}

export interface AdminCurriculumGrade {
  /** "grade7" */
  grade: string;
  /** "Grade 7 Math" */
  title: string;
  /** Students whose profile is in this grade. */
  students: number;
  chapters: number;
  lessons: AdminCurriculumLesson[];
  /** Set when this grade's curriculum could not be read; the other grades still load. */
  error?: string;
}
