/**
 * The grades a student can be enrolled in, and how they are written.
 *
 * A student's grade is stored once, as an id ("grade7") on their
 * StudentProfile. It is chosen at sign-up and can only be changed from the
 * Profile page; every student screen reads it from there. These helpers keep
 * the sign-up form, the header, the Profile page and the API on the same list
 * and the same labels.
 */

export const STUDENT_GRADE_IDS = [
  "grade1", "grade2", "grade3", "grade4", "grade5", "grade6",
  "grade7", "grade8", "grade9", "grade10", "grade11", "grade12",
] as const;

export type StudentGradeId = (typeof STUDENT_GRADE_IDS)[number];

/** What a profile gets when nothing else says which grade the student is in. */
export const DEFAULT_STUDENT_GRADE: StudentGradeId = "grade1";

export function isStudentGrade(value: unknown): value is StudentGradeId {
  return typeof value === "string" && (STUDENT_GRADE_IDS as readonly string[]).includes(value);
}

/**
 * The grade id a value names, or null. Accepts the stored form ("grade7") and
 * the forms a person or an older client might send ("Grade 7", "7").
 */
export function toStudentGrade(value: unknown): StudentGradeId | null {
  if (typeof value === "number") return toStudentGrade(String(value));
  if (typeof value !== "string") return null;
  const match = /^(?:grade\s*)?(\d{1,2})$/i.exec(value.trim());
  const id = match ? `grade${Number(match[1])}` : "";
  return isStudentGrade(id) ? id : null;
}

/** "grade7" → "Grade 7 Math" (or "Grade 7" without the subject). Unknown values are shown as given. */
export function gradeLabel(grade: string, { subject = true }: { subject?: boolean } = {}): string {
  const match = /^grade(\d{1,2})$/i.exec(grade.trim());
  if (!match) return grade;
  return `Grade ${Number(match[1])}${subject ? " Math" : ""}`;
}

/** Options for a grade picker, in order. */
export const STUDENT_GRADE_OPTIONS: { value: StudentGradeId; label: string }[] = STUDENT_GRADE_IDS.map((value) => ({
  value,
  label: gradeLabel(value),
}));
