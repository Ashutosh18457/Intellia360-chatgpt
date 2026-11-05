"use client";

/**
 * /admin/plans — what Intellia360 sells. For each plan (Core, Plus, Ultra and
 * the IntelliaPlay add-on): whether it is on sale, its name, description and
 * feature list on the pricing page, and — for memberships — what it unlocks.
 *
 * Limits apply at once to everyone on the plan. Taking a plan off sale stops
 * new purchases; people already on it keep it until it ends. Prices are on
 * /admin/pricing.
 */
import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import AdminLayout from "@/components/admin/AdminLayout";
import { Sparkles } from "@/components/admin/icons";
import { apiFetch } from "@/lib/api";
import type { TierLimits } from "@intellia360/shared/billing/plans";
import type { AdminPlanRow } from "@intellia360/shared/types/api/billing";

// admin.css redefines Tailwind's `.border` with a 0px width, so fields set
// their border inline (as the invoice modal on /admin/payments does).
const FIELD: React.CSSProperties = { border: "1.5px solid #cbd5e1", background: "#ffffff" };

interface Draft {
  tier: AdminPlanRow["tier"];
  product: AdminPlanRow["product"];
  name: string;
  tagline: string;
  highlights: string;
  onSale: boolean;
  featured: boolean;
  sortOrder: string;
  unlimitedTutor: boolean;
  aiTutorPerDay: string;
  learningPath: boolean;
  gemMultiplier: string;
  monthlyBonusGems: string;
  prioritySupport: boolean;
  updatedBy: string | null;
  updatedAt: string | null;
}

function toDraft(p: AdminPlanRow): Draft {
  const l: TierLimits | null = p.limits;
  return {
    tier: p.tier,
    product: p.product,
    name: p.name,
    tagline: p.tagline,
    highlights: p.highlights.join("\n"),
    onSale: p.onSale,
    featured: p.featured,
    sortOrder: String(p.sortOrder),
    unlimitedTutor: l?.aiTutorPerDay === null,
    aiTutorPerDay: l?.aiTutorPerDay === null || !l ? "" : String(l.aiTutorPerDay),
    learningPath: l?.learningPath ?? false,
    gemMultiplier: String(l?.gemMultiplier ?? 1),
    monthlyBonusGems: String(l?.monthlyBonusGems ?? 0),
    prioritySupport: l?.prioritySupport ?? false,
    updatedBy: p.updatedBy,
    updatedAt: p.updatedAt,
  };
}

function toPayload(d: Draft) {
  const int = (s: string) => (s.trim() === "" ? NaN : Number(s));
  return {
    tier: d.tier,
    name: d.name,
    tagline: d.tagline,
    highlights: d.highlights.split("\n").map((h) => h.trim()).filter(Boolean),
    onSale: d.onSale,
    featured: d.featured,
    sortOrder: int(d.sortOrder),
    limits:
      d.product === "MEMBERSHIP"
        ? {
            aiTutorPerDay: d.unlimitedTutor ? null : int(d.aiTutorPerDay),
            learningPath: d.learningPath,
            gemMultiplier: int(d.gemMultiplier),
            monthlyBonusGems: int(d.monthlyBonusGems),
            prioritySupport: d.prioritySupport,
          }
        : null,
  };
}

async function loadPlans(): Promise<{ ok: boolean; message: string; data?: AdminPlanRow[] }> {
  try {
    const res = await apiFetch("/api/admin/billing/plans", { cache: "no-store" });
    const json = await res.json().catch(() => null);
    return { ok: res.ok && json?.success, message: json?.message ?? `Could not load plans (${res.status}).`, data: json?.data };
  } catch {
    return { ok: false, message: "Could not reach the API." };
  }
}

export default function AdminPlansPage() {
  const [saved, setSaved] = useState<AdminPlanRow[]>([]);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  const show = useCallback((res: Awaited<ReturnType<typeof loadPlans>>) => {
    if (res.ok && res.data) {
      setSaved(res.data);
      setDrafts(res.data.map(toDraft));
    } else {
      setMessage({ ok: false, text: res.message });
    }
  }, []);

  useEffect(() => {
    void loadPlans().then(show);
  }, [show]);

  const update = (tier: Draft["tier"], patch: Partial<Draft>) =>
    setDrafts((list) => list.map((d) => (d.tier === tier ? { ...d, ...patch } : d)));

  const dirty = JSON.stringify(drafts.map(toPayload)) !== JSON.stringify(saved.map(toDraft).map(toPayload));

  const save = async () => {
    const turningOff = drafts.filter((d) => !d.onSale && saved.find((s) => s.tier === d.tier)?.onSale);
    if (turningOff.length && !window.confirm(`Take ${turningOff.map((d) => d.name).join(", ")} off sale? Nobody can buy it any more; people already on it keep it until it ends.`)) {
      return;
    }
    setSaving(true);
    setMessage(null);
    try {
      const res = await apiFetch("/api/admin/billing/plans", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plans: drafts.map(toPayload) }),
      });
      const json = await res.json().catch(() => null);
      if (res.ok && json?.success && json.data) {
        setSaved(json.data);
        setDrafts((json.data as AdminPlanRow[]).map(toDraft));
        setMessage({ ok: true, text: "Plans saved. The pricing page and every learner's limits now use them." });
      } else {
        setMessage({ ok: false, text: json?.message ?? `Save failed (${res.status}).` });
      }
    } catch {
      setMessage({ ok: false, text: "Could not reach the API." });
    } finally {
      setSaving(false);
    }
  };

  return (
    <AdminLayout>
      <div className="space-y-6">
        <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 mb-2">
              <div className="w-9 h-9 rounded-xl bg-violet-100 text-violet-600 flex items-center justify-center">
                <Sparkles className="w-5 h-5" />
              </div>
              <span className="text-xs font-bold uppercase tracking-wide text-violet-600">Finance & Billing</span>
            </div>
            <h1 className="text-2xl md:text-3xl font-extrabold text-slate-900">Plans</h1>
            <p className="text-sm text-slate-500 mt-1 max-w-2xl">
              What is on sale, how each plan is described on the pricing page, and what each membership unlocks. Limits
              apply at once to everyone on the plan. Prices are on <Link href="/admin/pricing" className="font-semibold text-indigo-600">Pricing</Link>.
            </p>
          </div>
          <div className="flex gap-2">
            <button type="button" className="admin-btn-secondary" disabled={!dirty || saving} onClick={() => setDrafts(saved.map(toDraft))}>
              Discard
            </button>
            <button type="button" className="admin-btn-primary" disabled={!dirty || saving} onClick={() => void save()}>
              {saving ? "Saving…" : "Save plans"}
            </button>
          </div>
        </div>

        {message && (
          <p className={`rounded-xl px-4 py-3 text-sm font-semibold ${message.ok ? "bg-green-50 text-green-700" : "bg-red-50 text-red-700"}`} role="status">
            {message.text}
          </p>
        )}

        <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
          {drafts.map((d) => (
            <section key={d.tier} className="admin-card p-5 space-y-4" aria-label={`${d.name} plan`}>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="text-xs font-bold uppercase tracking-wide text-slate-400">
                    {d.product === "INTELLIAPLAY" ? "Add-on" : "Membership"} · {d.tier}
                  </p>
                  <h2 className="text-lg font-extrabold text-slate-900">{d.name || "Untitled"}</h2>
                </div>
                <div className="flex flex-wrap items-center gap-4 text-sm font-semibold text-slate-700">
                  <label className="flex items-center gap-2">
                    <input type="checkbox" checked={d.onSale} onChange={(e) => update(d.tier, { onSale: e.target.checked })} />
                    On sale
                  </label>
                  {d.product === "MEMBERSHIP" && (
                    <label className="flex items-center gap-2">
                      <input type="checkbox" checked={d.featured} onChange={(e) => update(d.tier, { featured: e.target.checked })} />
                      &ldquo;Most popular&rdquo;
                    </label>
                  )}
                  <label className="flex items-center gap-2">
                    Order
                    <input
                      type="number"
                      min={0}
                      max={99}
                      value={d.sortOrder}
                      onChange={(e) => update(d.tier, { sortOrder: e.target.value })}
                      className="w-16 rounded-lg px-2 py-1"
                      style={FIELD}
                    />
                  </label>
                </div>
              </div>

              <span
                className={`inline-block rounded-full px-3 py-1 text-xs font-bold ${d.onSale ? "bg-green-100 text-green-700" : "bg-slate-100 text-slate-500"}`}
              >
                {d.onSale ? "On sale" : "Off sale — not shown on the pricing page"}
              </span>

              <label className="grid gap-1 text-xs font-semibold text-slate-600">
                Name
                <input value={d.name} maxLength={40} onChange={(e) => update(d.tier, { name: e.target.value })} className="rounded-lg px-3 py-2 text-sm" style={FIELD} />
              </label>
              <label className="grid gap-1 text-xs font-semibold text-slate-600">
                Description
                <input value={d.tagline} maxLength={160} onChange={(e) => update(d.tier, { tagline: e.target.value })} className="rounded-lg px-3 py-2 text-sm" style={FIELD} />
              </label>
              <label className="grid gap-1 text-xs font-semibold text-slate-600">
                Features on the pricing page (one per line)
                <textarea
                  value={d.highlights}
                  rows={5}
                  onChange={(e) => update(d.tier, { highlights: e.target.value })}
                  className="rounded-lg px-3 py-2 text-sm"
                  style={FIELD}
                />
              </label>

              {d.product === "MEMBERSHIP" && (
                <div className="grid gap-3 rounded-xl bg-slate-50 p-4">
                  <p className="text-xs font-bold uppercase tracking-wide text-slate-500">What it unlocks</p>
                  <div className="flex flex-wrap items-end gap-4 text-sm">
                    <label className="grid gap-1 text-xs font-semibold text-slate-600">
                      AI Tutor questions a day
                      <input
                        type="number"
                        min={0}
                        value={d.aiTutorPerDay}
                        disabled={d.unlimitedTutor}
                        onChange={(e) => update(d.tier, { aiTutorPerDay: e.target.value })}
                        className="w-28 rounded-lg px-3 py-2 text-sm"
                        style={FIELD}
                      />
                    </label>
                    <label className="flex items-center gap-2 pb-2 text-sm font-semibold text-slate-700">
                      <input type="checkbox" checked={d.unlimitedTutor} onChange={(e) => update(d.tier, { unlimitedTutor: e.target.checked })} />
                      Unlimited
                    </label>
                    <label className="grid gap-1 text-xs font-semibold text-slate-600">
                      Gem multiplier
                      <input
                        type="number"
                        min={1}
                        max={10}
                        value={d.gemMultiplier}
                        onChange={(e) => update(d.tier, { gemMultiplier: e.target.value })}
                        className="w-20 rounded-lg px-3 py-2 text-sm"
                        style={FIELD}
                      />
                    </label>
                    <label className="grid gap-1 text-xs font-semibold text-slate-600">
                      Bonus gems a month
                      <input
                        type="number"
                        min={0}
                        value={d.monthlyBonusGems}
                        onChange={(e) => update(d.tier, { monthlyBonusGems: e.target.value })}
                        className="w-28 rounded-lg px-3 py-2 text-sm"
                        style={FIELD}
                      />
                    </label>
                  </div>
                  <div className="flex flex-wrap gap-5 text-sm font-semibold text-slate-700">
                    <label className="flex items-center gap-2">
                      <input type="checkbox" checked={d.learningPath} onChange={(e) => update(d.tier, { learningPath: e.target.checked })} />
                      Learning Path recommendations and Smart Practice
                    </label>
                    <label className="flex items-center gap-2">
                      <input type="checkbox" checked={d.prioritySupport} onChange={(e) => update(d.tier, { prioritySupport: e.target.checked })} />
                      Priority support
                    </label>
                  </div>
                  <p className="text-xs text-slate-500">
                    Every membership includes all lessons, quizzes and games. The feature list above is what buyers read;
                    keep it in step with these limits.
                  </p>
                </div>
              )}

              {d.updatedAt && (
                <p className="text-xs text-slate-400">
                  Last changed {new Date(d.updatedAt).toLocaleString("en-IN")} by {d.updatedBy ?? "—"}
                </p>
              )}
            </section>
          ))}
        </div>
      </div>
    </AdminLayout>
  );
}
