/**
 * Validation for a student's grade wherever an API accepts one: sign-up and
 * the Profile page. The grade is stored once, as an id ("grade7") on the
 * StudentProfile, and every student screen and API reads it from there, so
 * only a grade students can actually study is accepted.
 */
import { z } from "zod";
import { toStudentGrade, type StudentGradeId } from "@intellia360/shared/content/grades";

export const GRADE_MESSAGE = "Choose a grade from Grade 1 to Grade 12";

/** A grade id, from "grade7", "Grade 7" or "7"; anything else is a validation error. */
export const StudentGradeSchema = z.string().trim().transform((value, ctx): StudentGradeId => {
  const grade = toStudentGrade(value);
  if (!grade) {
    ctx.addIssue({ code: "custom", message: GRADE_MESSAGE });
    return z.NEVER;
  }
  return grade;
});
