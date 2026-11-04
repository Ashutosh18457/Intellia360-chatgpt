/**
 * Administrator views and actions: the price book, every purchase,
 * complimentary grants and a manual sync with Razorpay.
 */
import { isValidPlan, productForTier, type BillingProduct, type PlanTier } from "@intellia360/shared/billing/plans";
import type {
  AdminGrantRow,
  AdminPriceBook,
  AdminSubscriptionRow,
} from "@intellia360/shared/types/api/billing";
import { billingEnabled, DAY_MS, razorpayKeys } from "./config";
import { BillingError, type BillingDb, type BillingDeps } from "./deps";
import { activePrices, currentPrices, ensurePriceBook } from "./catalog";
import { FINAL_STATUSES, syncPurchase, toSubscriptionView } from "./subscriptions";
import type { SubscriptionRow } from "./access";

export async function adminPriceBook(db: BillingDb): Promise<AdminPriceBook> {
  const settings = await ensurePriceBook(db);
  const prices = currentPrices(await activePrices(db));
  return {
    prices: prices
      .map((p) => ({
        id: p.id,
        product: p.product as BillingProduct,
        tier: p.tier as PlanTier,
        interval: p.interval as AdminPriceBook["prices"][number]["interval"],
        currency: p.currency,
        amountMinor: p.amountMinor,
        version: p.version,
        createdAt: p.createdAt.toISOString(),
        createdBy: p.createdBy,
      }))
      .sort((a, b) => a.currency.localeCompare(b.currency)),
    familyDiscountPercent: settings.familyDiscountPercent,
    trialDays: settings.trialDays,
    gatewayConfigured: razorpayKeys() !== null,
    billingEnabled: billingEnabled(),
  };
}

async function userNames(db: BillingDb, ids: string[]) {
  const users = ids.length
    ? await db.user.findMany({ where: { id: { in: [...new Set(ids)] } }, select: { id: true, name: true, email: true } })
    : [];
  return new Map(users.map((u) => [u.id, u]));
}

export async function adminSubscriptions(
  db: BillingDb,
  filter: { status?: string | null; product?: string | null },
  now: Date
): Promise<AdminSubscriptionRow[]> {
  const rows = (await db.membershipSubscription.findMany({
    where: {
      ...(filter.status ? { status: filter.status } : { status: { not: "CREATED" } }),
      ...(filter.product ? { product: filter.product } : {}),
    },
    orderBy: { createdAt: "desc" },
    take: 200,
  })) as SubscriptionRow[];
  const users = await userNames(db, rows.flatMap((r) => [r.payerUserId, ...r.learnerIds]));
  const names = new Map([...users.values()].map((u) => [u.id, u.name]));
  return rows.map((r) => ({
    ...toSubscriptionView(r, names, now),
    payer: users.get(r.payerUserId) ?? { id: r.payerUserId, name: "Deleted account", email: "" },
    gatewayId: r.gatewayId,
  }));
}

export async function adminGrants(db: BillingDb): Promise<AdminGrantRow[]> {
  const rows = await db.membershipGrant.findMany({ orderBy: { createdAt: "desc" }, take: 200 });
  const users = await userNames(db, rows.map((r) => r.userId));
  return rows.map((r) => ({
    id: r.id,
    user: users.get(r.userId) ?? { id: r.userId, name: "Deleted account", email: "" },
    product: r.product as BillingProduct,
    tier: r.tier as PlanTier,
    validUntil: r.validUntil.toISOString(),
    reason: r.reason,
    grantedBy: r.grantedBy,
    revokedAt: r.revokedAt?.toISOString() ?? null,
    createdAt: r.createdAt.toISOString(),
  }));
}

export async function createGrant(
  db: BillingDb,
  admin: { email: string },
  input: { email: string; tier: PlanTier; days: number; reason?: string | null },
  now: Date
) {
  const product = productForTier(input.tier);
  if (!isValidPlan(product, input.tier)) throw new BillingError("Unknown plan.");
  if (!Number.isInteger(input.days) || input.days < 1 || input.days > 3660) {
    throw new BillingError("Days must be a whole number from 1 to 3660.");
  }
  const user = await db.user.findUnique({ where: { email: input.email.trim().toLowerCase() } });
  if (!user || user.deletedAt) throw new BillingError("No active account has that email.", 404);

  return db.membershipGrant.create({
    data: {
      userId: user.id,
      product,
      tier: input.tier,
      validUntil: new Date(now.getTime() + input.days * DAY_MS),
      reason: input.reason?.trim() || null,
      grantedBy: admin.email,
    },
  });
}

export async function revokeGrant(db: BillingDb, id: string, now: Date) {
  const grant = await db.membershipGrant.findUnique({ where: { id } });
  if (!grant) throw new BillingError("Grant not found.", 404);
  if (grant.revokedAt) return grant;
  return db.membershipGrant.update({ where: { id }, data: { revokedAt: now } });
}

/**
 * Re-read every purchase that can still change from Razorpay. Repairs anything
 * a missed webhook left behind.
 */
export async function reconcileAll(deps: BillingDeps, limit = 200): Promise<{ checked: number; failed: number }> {
  if (!razorpayKeys()) throw new BillingError("Razorpay keys are not configured.", 503);
  const now = deps.now().getTime();
  const open = ((await deps.db.membershipSubscription.findMany({
    where: { status: { in: ["CREATED", "AUTHENTICATED", "ACTIVE", "PENDING", "HALTED", "PAUSED"] } },
    orderBy: { updatedAt: "asc" },
    take: limit,
  })) as SubscriptionRow[]).filter(
    (r) => !FINAL_STATUSES.has(r.status) && !(r.status === "CREATED" && now - r.createdAt.getTime() > 2 * DAY_MS)
  );

  let failed = 0;
  for (const record of open) {
    try {
      await syncPurchase(deps, record);
    } catch (err) {
      failed++;
      console.error("[billing/reconcile]", record.id, (err as Error).message);
    }
  }
  return { checked: open.length, failed };
}
