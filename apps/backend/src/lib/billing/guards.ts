/**
 * Route guards for paid features. A locked feature answers 402 with the plan
 * that unlocks it, so the portal can offer the right upgrade:
 *
 *   { success: false, message, upgrade: { product, tier } }
 *
 * New IntelliaPlay game routes call requireIntelliaPlay() after the session
 * check and return its response when it is not null.
 */
import { NextResponse } from "next/server";
import type { BillingProduct, PlanTier } from "@intellia360/shared/billing/plans";
import type { MembershipAccess } from "@intellia360/shared/types/api/billing";
import type { UserRole } from "@intellia360/shared/types/auth";
import { db } from "@/lib/db";
import { membershipAccess } from "./access";

export function upgradeRequired(message: string, product: BillingProduct, tier: PlanTier): NextResponse {
  return NextResponse.json({ success: false, message, upgrade: { product, tier } }, { status: 402 });
}

export async function accessFor(session: { userId: string; role: UserRole }): Promise<MembershipAccess> {
  return membershipAccess(db, session, new Date());
}

export async function requireIntelliaPlay(session: { userId: string; role: UserRole }): Promise<NextResponse | null> {
  const access = await accessFor(session);
  return access.intelliaPlay
    ? null
    : upgradeRequired("IntelliaPlay is a separate add-on. Get it on your membership page.", "INTELLIAPLAY", "INTELLIAPLAY");
}

export async function requireLearningPath(session: { userId: string; role: UserRole }): Promise<NextResponse | null> {
  const access = await accessFor(session);
  return access.limits.learningPath
    ? null
    : upgradeRequired("Smart Practice is part of the Core, Plus and Ultra memberships.", "MEMBERSHIP", "CORE");
}
