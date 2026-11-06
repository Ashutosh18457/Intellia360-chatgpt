"use client";

import React from "react";
import { gradeLabel } from "@intellia360/shared/content/grades";

interface GradeDisplayProps {
  /** The grade on the student's profile, e.g. "grade7". */
  grade: string;
  /** False while the profile is loading; nothing is shown as the grade until then. */
  ready: boolean;
}

/**
 * The student's grade in the header. Read-only: the grade is set at sign-up
 * and changed only on the Profile page, so every screen shows the same one.
 */
export default function GradeDisplay({ grade, ready }: GradeDisplayProps) {
  return (
    <div className="grade-selector grade-display" aria-live="polite" aria-busy={!ready}>
      <span className="grade-text">{ready ? gradeLabel(grade) : "Loading…"}</span>
    </div>
  );
}
