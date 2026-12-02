"use client";

/**
 * A grade card on the public courses page ("Grade 3 Mathematics → Start
 * Learning") brings a student here with ?openGrade=grade3. Their lessons follow
 * the grade on their profile, so when the two differ the student is offered
 * the switch (the same change the Profile page makes) instead of silently
 * landing in their own grade.
 */
import { useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { gradeLabel, isStudentGrade } from "@intellia360/shared/content/grades";
import { useStudentContext } from "@/context/StudentContext";

export const OPEN_GRADE_PARAM = "openGrade";

export default function GradeSwitchOffer() {
  const wanted = useSearchParams().get(OPEN_GRADE_PARAM);
  const { currentGrade, gradeReady, switchGrade } = useStudentContext();
  const router = useRouter();
  const pathname = usePathname();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  if (!gradeReady || !isStudentGrade(wanted) || wanted === currentGrade) return null;

  const close = () => router.replace(pathname);
  const accept = async () => {
    setBusy(true);
    const ok = await switchGrade(wanted);
    setBusy(false);
    if (ok) close();
    else setFailed(true);
  };

  return (
    <div
      role="status"
      style={{
        display: "flex",
        flexWrap: "wrap",
        alignItems: "center",
        justifyContent: "space-between",
        gap: 12,
        margin: "16px 24px 0",
        padding: "14px 18px",
        borderRadius: 16,
        background: "#eef2ff",
        border: "1px solid #c7d2fe",
        color: "#1e1b4b",
        fontSize: 14,
      }}
    >
      <span>
        You chose <strong>{gradeLabel(wanted)}</strong>. Your lessons are in{" "}
        <strong>{gradeLabel(currentGrade)}</strong>.
        {failed && <span style={{ color: "#b91c1c" }}> The grade couldn&apos;t be changed. Try again from your Profile.</span>}
      </span>
      <span style={{ display: "flex", gap: 8 }}>
        <button
          type="button"
          disabled={busy}
          onClick={() => void accept()}
          style={{ padding: "8px 14px", borderRadius: 10, background: "#4f46e5", color: "#fff", fontWeight: 700 }}
        >
          {busy ? "Switching…" : `Switch to ${gradeLabel(wanted)}`}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={close}
          style={{ padding: "8px 14px", borderRadius: 10, background: "#fff", color: "#4338ca", fontWeight: 700, border: "1px solid #c7d2fe" }}
        >
          Stay in {gradeLabel(currentGrade)}
        </button>
      </span>
    </div>
  );
}
