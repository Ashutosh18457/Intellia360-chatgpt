"use client";

import React, { useState } from "react";
import { gradeLabel, STUDENT_GRADE_OPTIONS } from "@intellia360/shared/content/grades";

interface GradeDisplayProps {
  /** The grade on the student's profile, e.g. "grade7". */
  grade: string;
  /** False while the profile is loading; nothing is shown as the grade until then. */
  ready: boolean;
  /**
   * Given only for a demo (full access) account, which may move between every
   * grade from here. Resolves false when the change was refused.
   */
  onSwitch?: (grade: string) => Promise<boolean>;
}

/**
 * The student's grade in the header. For students it is a label: the grade is
 * set at sign-up and changed only on the Profile page, so every screen shows
 * the same one. A demo account gets a picker for every grade instead.
 */
export default function GradeDisplay({ grade, ready, onSwitch }: GradeDisplayProps) {
  const [switching, setSwitching] = useState(false);
  const [failed, setFailed] = useState(false);

  if (!ready || !onSwitch) {
    return (
      <div className="grade-selector grade-display" aria-live="polite" aria-busy={!ready}>
        <span className="grade-text">{ready ? gradeLabel(grade) : "Loading…"}</span>
      </div>
    );
  }

  const change = async (next: string) => {
    if (next === grade) return;
    setSwitching(true);
    setFailed(false);
    const ok = await onSwitch(next);
    setSwitching(false);
    setFailed(!ok);
  };

  return (
    <div
      className="grade-selector"
      style={{ position: "relative" }}
      title={failed ? "Could not switch grade. Try again." : "Demo account: switch to any grade"}
    >
      <select
        value={grade}
        onChange={(e) => void change(e.target.value)}
        disabled={switching}
        aria-label="Switch grade (demo account)"
        style={{ position: "absolute", inset: 0, width: "100%", height: "100%", opacity: 0, cursor: "pointer" }}
      >
        {STUDENT_GRADE_OPTIONS.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>

      <span className="grade-text" aria-live="polite">
        {switching ? "Switching…" : gradeLabel(grade)}
      </span>
      <span className="grade-arrow" aria-hidden="true">
        {failed ? "!" : "▾"}
      </span>
    </div>
  );
}
