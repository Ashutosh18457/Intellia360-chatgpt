/**
 * Intellia360 — learner accounts that use the whole site without a membership
 *
 *   node scripts/create-full-access-accounts.mjs --email a@example.com --email b@example.com
 *                                                [--name "Demo Student"] [--role STUDENT|PARENT]
 *                                                [--dry-run]
 *
 * Why this exists
 * ───────────────
 * Once sales are open, a student or parent account needs a membership to use
 * the student portal. Demo, review and staff accounts should not have to buy
 * one. Each account named here gets complimentary access to the top membership
 * (Ultra) and the IntelliaPlay add-on until 2099, through the same
 * MembershipGrant rows as /admin/memberships → Complimentary access, so they
 * are listed there and can be revoked there.
 *
 * What it does per email
 * ──────────────────────
 *   • no account: creates one (same rules as /admin/users: verified email and a
 *     learner profile) with a random password, printed once at the end;
 *   • an existing student or parent account: keeps its password and only adds
 *     the access it is missing;
 *   • a deactivated account, or a teacher/editor/admin account: skipped (staff
 *     roles never need a membership).
 *
 * It is safe to re-run: access already in place is not granted twice.
 */
import crypto from "node:crypto";
import { createRequire } from "node:module";
import { loadEnv, requireEnv } from "./lib/backup-common.mjs";

const require = createRequire(import.meta.url);
loadEnv();
requireEnv("DATABASE_URL");

const { PrismaClient } = require("@prisma/client");
const bcrypt = require("bcryptjs");
const db = new PrismaClient({ log: ["error"] });

const log = (...p) => console.log(`[full-access] ${p.join(" ")}`);

function args(flag) {
  const out = [];
  process.argv.forEach((a, i) => {
    if (a === flag && process.argv[i + 1]) out.push(process.argv[i + 1]);
  });
  return out;
}
const has = (flag) => process.argv.includes(flag);

const EMAILS = args("--email").map((e) => e.trim().toLowerCase());
const NAMES = args("--name");
const ROLE = (args("--role")[0] ?? "STUDENT").toUpperCase();
const DRY_RUN = has("--dry-run");

// Far enough ahead to never lapse in practice; revoke at /admin/memberships.
const ACCESS_UNTIL = new Date("2099-12-31T23:59:59.000Z");
const ACCESS = [
  { product: "MEMBERSHIP", tier: "ULTRA" },
  { product: "INTELLIAPLAY", tier: "INTELLIAPLAY" },
];
const GRANTED_BY = "script:create-full-access-accounts";
const REASON = "Full access account (no membership needed)";
const LEARNER_ROLES = ["STUDENT", "PARENT"];
const SALT_ROUNDS = 12; // src/lib/auth/hash.ts

/** Meets the site's password rules: 8+ characters, a letter, a number, a symbol. */
function randomPassword() {
  return `Ia-${crypto.randomBytes(9).toString("base64url")}-${crypto.randomInt(10, 100)}`;
}

/** Best effort, like recordAudit in src/lib/audit.ts: a failed audit row never undoes the change. */
async function audit(action, entityType, entityId, summary, after) {
  try {
    await db.auditLog.create({ data: { actorEmail: GRANTED_BY, action, entityType, entityId, summary, after } });
  } catch (err) {
    console.error(`[full-access] audit not recorded for ${action}: ${err.message}`);
  }
}

async function createAccount(email, name) {
  const password = randomPassword();
  const hashed = await bcrypt.hash(password, SALT_ROUNDS);
  const user = await db.$transaction(async (tx) => {
    const u = await tx.user.create({
      data: { name, email, password: hashed, role: ROLE, emailVerified: true },
      select: { id: true },
    });
    // Same learner profile as an account created at /admin/users.
    await tx.studentProfile.create({
      data: { userId: u.id, grade: "grade1", xpPoints: 0, learningGems: 0, streakDays: 1, lastActiveDate: new Date() },
    });
    return u;
  });
  await audit("user.create", "User", user.id, `Created ${email} as ${ROLE} (full access account)`, { role: ROLE });
  return { id: user.id, password };
}

/** Grants the access this learner is missing; returns what was added. */
async function grantFullAccess(userId, email) {
  const added = [];
  for (const { product, tier } of ACCESS) {
    const existing = await db.membershipGrant.findFirst({
      where: { userId, product, tier, revokedAt: null, validUntil: { gte: ACCESS_UNTIL } },
      select: { id: true },
    });
    if (existing) continue;
    added.push(tier);
    if (DRY_RUN) continue;
    const grant = await db.membershipGrant.create({
      data: { userId, product, tier, validUntil: ACCESS_UNTIL, reason: REASON, grantedBy: GRANTED_BY },
    });
    await audit("billing.grant.create", "MembershipGrant", grant.id, `Granted ${tier} to ${email} until 2099 (full access account)`, {
      tier,
      validUntil: ACCESS_UNTIL.toISOString(),
    });
  }
  return added;
}

async function main() {
  if (EMAILS.length === 0) {
    console.error('Usage: node scripts/create-full-access-accounts.mjs --email a@example.com [--email b@example.com] [--name "Name"] [--role STUDENT|PARENT] [--dry-run]');
    process.exit(1);
  }
  const invalid = EMAILS.filter((e) => !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(e));
  if (invalid.length) throw new Error(`Not an email address: ${invalid.join(", ")}`);
  if (!LEARNER_ROLES.includes(ROLE)) throw new Error(`--role must be STUDENT or PARENT, not ${ROLE}.`);
  if (DRY_RUN) log("dry run: nothing will be written");

  const results = [];
  for (const [i, email] of EMAILS.entries()) {
    const name = NAMES[i]?.trim() || (EMAILS.length > 1 ? `Full Access ${i + 1}` : "Full Access");
    const user = await db.user.findUnique({ where: { email }, select: { id: true, role: true, deletedAt: true } });

    if (user?.deletedAt) {
      results.push({ email, status: "skipped: deactivated, restore it at /admin/users first" });
      continue;
    }
    if (user && !LEARNER_ROLES.includes(user.role)) {
      results.push({ email, status: `skipped: ${user.role} accounts never need a membership` });
      continue;
    }

    let id = user?.id ?? null;
    let password = null;
    if (!user && !DRY_RUN) ({ id, password } = await createAccount(email, name));

    const added = id ? await grantFullAccess(id, email) : ACCESS.map((a) => a.tier);
    const status = !user
      ? `${DRY_RUN ? "would create" : "created"} as ${ROLE} with ${added.join(" + ")}`
      : added.length
        ? `existing ${user.role} account, ${DRY_RUN ? "would add" : "added"} ${added.join(" + ")}`
        : `existing ${user.role} account, already has full access`;
    results.push({ email, status, password });
  }

  for (const r of results) {
    log(`${r.email}: ${r.status}`);
    if (r.password) log(`  password: ${r.password}   (shown once; the owner can change it after signing in)`);
  }
  log(`access until ${ACCESS_UNTIL.toISOString().slice(0, 10)}; revoke at /admin/memberships`);
}

main()
  .catch((err) => {
    console.error(`[full-access] failed: ${err.message}`);
    process.exitCode = 1;
  })
  .finally(() => db.$disconnect());
