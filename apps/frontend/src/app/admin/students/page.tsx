"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import AdminLayout from "@/components/admin/AdminLayout";
import ReusableTable, { ColumnDef } from "@/components/admin/ReusableTable";
import { createStudent, fetchStudents, updateStudent, deleteUser, StudentRow } from "@/data/admin/tables";
import { Users, Award, Zap } from "@/components/admin/icons";
import { gradeLabel, STUDENT_GRADE_OPTIONS } from "@intellia360/shared/content/grades";

/** Random per-account temp password — never reused across students. */
function generateTempPassword(): string {
  const bytes = new Uint8Array(12);
  crypto.getRandomValues(bytes);
  const random = Array.from(bytes, (b) => b.toString(36)).join("").slice(0, 10);
  return `Sg${random}!1`;
}

/* ─── Full access switch (Add and Edit) ─────────────────────────────────────── */
function FullAccessToggle({ checked, onChange }: { checked: boolean; onChange: (value: boolean) => void }) {
  return (
    <label style={{ display:"flex", gap:10, alignItems:"flex-start", padding:"10px 12px", borderRadius:10, border:"1.5px solid #e2e8f0", background: checked ? "#fff7ed" : "#fff", cursor:"pointer" }}>
      <input type="checkbox" checked={checked} onChange={e => onChange(e.target.checked)} style={{ marginTop:3 }} />
      <span style={{ display:"flex", flexDirection:"column", gap:2 }}>
        <span style={{ fontSize:13, fontWeight:700, color:"#1e1b4b" }}>Full access (demo account)</span>
        <span style={{ fontSize:11.5, color:"#64748b" }}>
          The whole site without paying, including IntelliaPlay and no daily limits, and every grade:
          a grade picker in the student&apos;s header switches between Grade 1 and Grade 12.
        </span>
      </span>
    </label>
  );
}

/* ─── Add Student Modal ─────────────────────────────────────────────────────── */
function AddStudentModal({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const [form, setForm] = useState({ name: "", email: "", grade: "grade1", school: "" });
  const [fullAccess, setFullAccess] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<{ emailVerified: boolean } | null>(null);
  const [error, setError] = useState("");
  const [tempPassword] = useState(generateTempPassword);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!form.name.trim() || !form.email.trim()) { setError("Name and email are required."); return; }
    setSaving(true); setError("");
    // The admin API, not public sign-up: sign-up signs whoever calls it in as
    // the new account, which signed the administrator out.
    const result = await createStudent({
      name: form.name.trim(),
      email: form.email.trim(),
      password: tempPassword,
      grade: form.grade,
      school: form.school.trim() || undefined,
      fullAccess,
    });
    setSaving(false);
    if (result.success) { setSaved({ emailVerified: result.emailVerified !== false }); onCreated(); }
    else { setError(result.message); }
  }

  const f = (k: keyof typeof form, label: string, type = "text", placeholder = "") => (
    <div style={{ display:"flex", flexDirection:"column", gap:4 }}>
      <label style={{ fontSize:12, fontWeight:600, color:"#475569" }}>{label}</label>
      <input type={type} style={{ padding:"9px 12px", borderRadius:8, border:"1.5px solid #e2e8f0", fontSize:13, outline:"none" }}
        placeholder={placeholder} value={form[k]} onChange={e => setForm(p => ({ ...p, [k]: e.target.value }))} />
    </div>
  );

  return (
    <div style={{ position:"fixed", inset:0, background:"rgba(0,0,0,.45)", display:"flex", alignItems:"center", justifyContent:"center", zIndex:9999 }} onClick={onClose}>
      <div style={{ background:"#fff", borderRadius:20, padding:32, width:460, maxWidth:"calc(100vw - 32px)", boxShadow:"0 20px 60px rgba(0,0,0,.2)" }} onClick={e => e.stopPropagation()}>
        {!saved ? (
          <>
            <div style={{ display:"flex", alignItems:"center", justifyContent:"space-between", marginBottom:20 }}>
              <h2 style={{ fontSize:20, fontWeight:800, color:"#1e1b4b", margin:0 }}>Add Student</h2>
              <button onClick={onClose} style={{ background:"none", border:"none", fontSize:18, cursor:"pointer", color:"#94a3b8" }}>✕</button>
            </div>
            {error && <p style={{ fontSize:12, color:"#dc2626", marginBottom:12 }}>⚠️ {error}</p>}
            <form onSubmit={handleSubmit} style={{ display:"flex", flexDirection:"column", gap:14 }}>
              {f("name",   "Full Name *",   "text",  "e.g. Alex Rivera")}
              {f("email",  "Email Address *","email", "student@school.com")}
              {f("school", "School (optional)", "text", "Oakridge Elementary")}
              <div style={{ display:"flex", flexDirection:"column", gap:4 }}>
                <label style={{ fontSize:12, fontWeight:600, color:"#475569" }}>Grade</label>
                <select value={form.grade} onChange={e => setForm(p => ({ ...p, grade: e.target.value }))}
                  style={{ padding:"9px 12px", borderRadius:8, border:"1.5px solid #e2e8f0", fontSize:13, outline:"none", background:"#fff" }}>
                  {STUDENT_GRADE_OPTIONS.map(g => <option key={g.value} value={g.value}>{g.label}</option>)}
                </select>
              </div>
              <FullAccessToggle checked={fullAccess} onChange={setFullAccess} />
              <div style={{ display:"flex", gap:10, justifyContent:"flex-end", marginTop:8 }}>
                <button type="button" onClick={onClose} style={{ padding:"9px 18px", border:"1.5px solid #e2e8f0", borderRadius:10, background:"#fff", fontSize:13, fontWeight:600, cursor:"pointer", color:"#475569" }}>Cancel</button>
                <button type="submit" disabled={saving} style={{ padding:"9px 20px", border:"none", borderRadius:10, background:"linear-gradient(135deg,#f97316,#ea580c)", color:"#fff", fontSize:13, fontWeight:700, cursor:"pointer", opacity:saving ? .6 : 1 }}>
                  {saving ? "Adding…" : "Add Student"}
                </button>
              </div>
            </form>
          </>
        ) : (
          <div style={{ textAlign:"center", padding:"20px 0" }}>
            <div style={{ fontSize:48, marginBottom:12 }}>🎓</div>
            <h2 style={{ fontSize:18, fontWeight:800, color:"#1e1b4b", marginBottom:8 }}>{fullAccess ? "Demo Account Added!" : "Student Added!"}</h2>
            <p style={{ fontSize:13, color:"#64748b", marginBottom:20 }}>
              Account created for <strong>{form.name}</strong> (<strong>{form.email}</strong>)
              {fullAccess ? " with full access to the site and every grade" : ""}.
              Temporary password: <code style={{background:"#f1f5f9",padding:"2px 6px",borderRadius:4}}>{tempPassword}</code>
              {saved.emailVerified
                ? " They can sign in now and change it from their profile."
                : " They need to verify their email before signing in: they can ask for the link at Resend verification on the sign-in page."}
            </p>
            <button onClick={onClose} style={{ padding:"10px 24px", border:"none", borderRadius:10, background:"linear-gradient(135deg,#f97316,#ea580c)", color:"#fff", fontWeight:700, cursor:"pointer" }}>Done</button>
          </div>
        )}
      </div>
    </div>
  );
}

/* ─── Edit Student Modal ────────────────────────────────────────────────────── */
function EditStudentModal({ student, onClose, onSaved }: { student: StudentRow; onClose: () => void; onSaved: () => void }) {
  const [name, setName] = useState(student.name);
  // The same grade the student sees in their header and changes on Profile.
  const [grade, setGrade] = useState(student.gradeId ?? "");
  const [fullAccess, setFullAccess] = useState(student.fullAccess);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const gradeChanged = grade !== "" && grade !== student.gradeId;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) { setError("Name is required."); return; }
    setSaving(true); setError("");
    const result = await updateStudent(student.id, {
      name: name.trim(),
      ...(gradeChanged ? { grade } : {}),
      ...(fullAccess !== student.fullAccess ? { fullAccess } : {}),
    });
    setSaving(false);
    if (result.success) { onSaved(); onClose(); }
    else { setError(result.message); }
  }

  return (
    <div style={{ position:"fixed", inset:0, background:"rgba(0,0,0,.45)", display:"flex", alignItems:"center", justifyContent:"center", zIndex:9999 }} onClick={onClose}>
      <div style={{ background:"#fff", borderRadius:20, padding:32, width:420, maxWidth:"calc(100vw - 32px)", boxShadow:"0 20px 60px rgba(0,0,0,.2)" }} onClick={e => e.stopPropagation()}>
        <div style={{ display:"flex", alignItems:"center", justifyContent:"space-between", marginBottom:20 }}>
          <h2 style={{ fontSize:20, fontWeight:800, color:"#1e1b4b", margin:0 }}>Edit Student</h2>
          <button onClick={onClose} style={{ background:"none", border:"none", fontSize:18, cursor:"pointer", color:"#94a3b8" }}>✕</button>
        </div>
        {error && <p style={{ fontSize:12, color:"#dc2626", marginBottom:12 }}>⚠️ {error}</p>}
        <form onSubmit={handleSubmit} style={{ display:"flex", flexDirection:"column", gap:14 }}>
          <div style={{ display:"flex", flexDirection:"column", gap:4 }}>
            <label style={{ fontSize:12, fontWeight:600, color:"#475569" }}>Full Name *</label>
            <input value={name} onChange={e => setName(e.target.value)}
              style={{ padding:"9px 12px", borderRadius:8, border:"1.5px solid #e2e8f0", fontSize:13, outline:"none" }} />
          </div>
          <div style={{ display:"flex", flexDirection:"column", gap:4 }}>
            <label htmlFor="edit-student-grade" style={{ fontSize:12, fontWeight:600, color:"#475569" }}>Grade</label>
            <select id="edit-student-grade" value={grade} onChange={e => setGrade(e.target.value)}
              style={{ padding:"9px 12px", borderRadius:8, border:"1.5px solid #e2e8f0", fontSize:13, outline:"none", background:"#fff" }}>
              {!student.gradeId && <option value="" disabled>Choose a grade</option>}
              {STUDENT_GRADE_OPTIONS.map(g => <option key={g.value} value={g.value}>{g.label}</option>)}
            </select>
            <span style={{ fontSize:11.5, color:"#64748b" }}>
              {gradeChanged
                ? `${student.name}'s lessons, courses and progress switch to ${gradeLabel(grade)} the next time they open the app.`
                : "The grade the student studies in. They can also change it on their Profile page."}
            </span>
          </div>
          <FullAccessToggle checked={fullAccess} onChange={setFullAccess} />
          {student.fullAccess && !fullAccess && (
            <span style={{ fontSize:11.5, color:"#b45309" }}>
              Turning this off makes it a normal learner account again: it needs a membership and keeps one grade.
            </span>
          )}
          <div style={{ display:"flex", gap:10, justifyContent:"flex-end", marginTop:8 }}>
            <button type="button" onClick={onClose} style={{ padding:"9px 18px", border:"1.5px solid #e2e8f0", borderRadius:10, background:"#fff", fontSize:13, fontWeight:600, cursor:"pointer", color:"#475569" }}>Cancel</button>
            <button type="submit" disabled={saving} style={{ padding:"9px 20px", border:"none", borderRadius:10, background:"linear-gradient(135deg,#f97316,#ea580c)", color:"#fff", fontSize:13, fontWeight:700, cursor:"pointer", opacity:saving ? .6 : 1 }}>
              {saving ? "Saving…" : "Save Changes"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

export default function AdminStudentsPage() {
  const [showAddModal, setShowAddModal] = useState(false);
  const [editingStudent, setEditingStudent] = useState<StudentRow | null>(null);
  const [students, setStudents] = useState<StudentRow[]>([]);
  const [loading, setLoading] = useState(true);

  const handleDeleteStudent = async (student: StudentRow) => {
    if (!window.confirm(`Delete ${student.name}? This cannot be undone.`)) return;
    const result = await deleteUser(student.id);
    if (result.success) loadStudents();
    else window.alert(result.message);
  };

  const loadStudents = () => {
    setLoading(true);
    fetchStudents().then((rows) => { setStudents(rows); setLoading(false); });
  };

  useEffect(() => { loadStudents(); }, []);

  // Users & Roles links a student here as /admin/students?edit=<userId>: open
  // their Edit window (grade, demo access) once the list has loaded.
  const editLinkHandled = useRef(false);
  useEffect(() => {
    if (loading || editLinkHandled.current) return;
    editLinkHandled.current = true;
    const id = new URLSearchParams(window.location.search).get("edit");
    const row = id ? students.find((s) => s.id === id) : undefined;
    // One-time deep-link handoff after the first load, not a render-driven update.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (row) setEditingStudent(row);
  }, [loading, students]);

  /* =========================================
     Dynamic Student Statistics
  ========================================= */

  const studentStats = useMemo(() => {
    const totalStudents = students.length;

    const activeStudents = students.filter(
      (student) => student.status === "Active"
    ).length;

    const inactiveStudents = students.filter(
      (student) => student.status !== "Active"
    ).length;

    const totalXP = students.reduce(
      (total, student) =>
        total + Number(student.xpPoints || 0),
      0
    );

    const totalGems = students.reduce(
      (total, student) =>
        total + Number(student.gems || 0),
      0
    );

    const activeRate =
      totalStudents > 0
        ? Math.round((activeStudents / totalStudents) * 100)
        : 0;

    return {
      totalStudents,
      activeStudents,
      inactiveStudents,
      totalXP,
      totalGems,
      activeRate,
    };
  }, [students]);

  /* =========================================
     Format Large Numbers
  ========================================= */

  const formatNumber = (value: number) => {
    return value.toLocaleString();
  };

  const formatXP = (value: number) => {
    if (value >= 1_000_000) {
      return `${(value / 1_000_000).toFixed(1)}M XP`;
    }

    if (value >= 1_000) {
      return `${(value / 1_000).toFixed(1)}K XP`;
    }

    return `${value.toLocaleString()} XP`;
  };

  /* =========================================
     Student Table Columns
  ========================================= */

  const studentColumns: ColumnDef<StudentRow>[] = [
    {
      header: "Student Name",
      accessor: (row: StudentRow) => (
        <div className="flex items-center gap-3">
          {/* Student Avatar */}
          <div className="student-avatar">
            <span>👦</span>
          </div>

          <div className="min-w-0">
            <div className="truncate font-semibold text-slate-900">
              {row.name}
            </div>

            <div className="text-xs text-slate-500">
              {row.grade}
              {row.fullAccess && (
                <span
                  title="Full access (demo account): the whole site and every grade"
                  style={{ marginLeft:6, padding:"1px 7px", borderRadius:999, background:"#fff7ed", color:"#c2410c", fontWeight:700, fontSize:10.5 }}
                >
                  Demo
                </span>
              )}
            </div>
          </div>
        </div>
      ),
    },

    {
      header: "School",
      accessor: "school",
    },

    {
      header: "XP Earned",
      accessor: (row: StudentRow) => (
        <span className="student-xp-badge">
          <Zap className="h-3.5 w-3.5" />
          {Number(row.xpPoints || 0).toLocaleString()} XP
        </span>
      ),
    },

    {
      header: "Gems",
      accessor: (row: StudentRow) => (
        <span className="student-gems-badge">
          💎 {Number(row.gems || 0).toLocaleString()}
        </span>
      ),
    },

    {
      header: "Last Activity",
      accessor: "lastActive",
    },

    {
      header: "Status",
      accessor: (row: StudentRow) => {
        const statusClass =
          row.status === "Active"
            ? "active"
            : "inactive";

        return (
          <span className={`status-badge ${statusClass}`}>
            <span className="status-dot" />
            {row.status}
          </span>
        );
      },
    },
  ];

  const studentRowActions = [
    { label: "Edit", onClick: (row: StudentRow) => setEditingStudent(row) },
    { label: "Delete", danger: true, onClick: handleDeleteStudent },
  ];

  return (
    <AdminLayout>
      {showAddModal && (
        <AddStudentModal
          onClose={() => setShowAddModal(false)}
          onCreated={loadStudents}
        />
      )}
      {editingStudent && (
        <EditStudentModal
          student={editingStudent}
          onClose={() => setEditingStudent(null)}
          onSaved={loadStudents}
        />
      )}
      <div className="admin-students-page">

        {/* =====================================
            Page Header
        ===================================== */}

        <div className="admin-page-header">
          <div>
            <div className="admin-breadcrumb">
              Admin / Students
            </div>

            <h1 className="admin-page-title">
              Students
            </h1>

            <p className="admin-page-subtitle">
              Monitor student engagement, XP, learning gems,
              activity and learning progress.
            </p>
          </div>

          <button className="admin-primary-button" onClick={() => setShowAddModal(true)}>
            + Add Student
          </button>
        </div>

        {/* =====================================
            Dynamic Statistics
        ===================================== */}

        <div className="student-stats-grid">

          {/* Total Students */}
          <div className="student-stat-card">
            <div className="student-stat-icon orange">
              <Users className="h-6 w-6" />
            </div>

            <div className="student-stat-content">
              <span>Total Learners</span>

              <strong>
                {formatNumber(
                  studentStats.totalStudents
                )}
              </strong>

              <small>
                Registered students
              </small>
            </div>
          </div>

          {/* Active Students */}
          <div className="student-stat-card">
            <div className="student-stat-icon green">
              <Users className="h-6 w-6" />
            </div>

            <div className="student-stat-content">
              <span>Active Learners</span>

              <strong>
                {formatNumber(
                  studentStats.activeStudents
                )}
              </strong>

              <small className="success-text">
                {studentStats.activeRate}% active
              </small>
            </div>
          </div>

          {/* Total XP */}
          <div className="student-stat-card">
            <div className="student-stat-icon amber">
              <Zap className="h-6 w-6" />
            </div>

            <div className="student-stat-content">
              <span>Total XP Awarded</span>

              <strong>
                {formatXP(studentStats.totalXP)}
              </strong>

              <small>
                Learning experience points
              </small>
            </div>
          </div>

          {/* Total Gems */}
          <div className="student-stat-card">
            <div className="student-stat-icon purple">
              <Award className="h-6 w-6" />
            </div>

            <div className="student-stat-content">
              <span>Total Gems</span>

              <strong>
                {formatNumber(
                  studentStats.totalGems
                )}
              </strong>

              <small>
                Learning rewards
              </small>
            </div>
          </div>
        </div>

        {/* =====================================
            Student Overview
        ===================================== */}

        <div className="student-overview-grid">

          {/* Engagement */}
          <div className="student-overview-card">

            <div className="student-overview-header">
              <div>
                <span>Student Engagement</span>

                <strong>
                  {studentStats.activeRate}%
                </strong>
              </div>

              <div className="overview-icon green">
                <Users className="h-5 w-5" />
              </div>
            </div>

            <div className="student-progress">
              <div
                className="student-progress-fill"
                style={{
                  width: `${studentStats.activeRate}%`,
                }}
              />
            </div>

            <p>
              {studentStats.activeStudents.toLocaleString()}{" "}
              active learners out of{" "}
              {studentStats.totalStudents.toLocaleString()}
            </p>
          </div>

          {/* Gamification */}
          <div className="student-overview-card">

            <div className="student-overview-header">
              <div>
                <span>Gamification Activity</span>

                <strong>
                  {formatXP(studentStats.totalXP)}
                </strong>
              </div>

              <div className="overview-icon amber">
                <Zap className="h-5 w-5" />
              </div>
            </div>

            <p className="student-overview-description">
              Total XP earned by students across the
              platform.
            </p>
          </div>

          {/* Rewards */}
          <div className="student-overview-card">

            <div className="student-overview-header">
              <div>
                <span>Learning Rewards</span>

                <strong>
                  {formatNumber(
                    studentStats.totalGems
                  )}
                </strong>
              </div>

              <div className="overview-icon purple">
                <Award className="h-5 w-5" />
              </div>
            </div>

            <p className="student-overview-description">
              Total learning gems earned by students.
            </p>
          </div>
        </div>

        {/* =====================================
            Student Directory
        ===================================== */}

        <div className="student-directory-card">
          <ReusableTable
            title="Student Directory & Gamification Records"
            subtitle={loading ? "Loading students…" : "Monitor student engagement, XP points, learning gems, activity and course progression."}
            data={students}
            columns={studentColumns}
            searchPlaceholder="Search student by name, grade or school..."
            primaryActionLabel="Add Student"
            onPrimaryAction={() => setShowAddModal(true)}
            rowActions={studentRowActions}
          />
        </div>
      </div>
    </AdminLayout>
  );
}