/**
 * Intellia360 — demo accounts that use the whole site and every grade
 *
 *   node scripts/create-full-access-accounts.mjs --email a@example.com --email b@example.com
 *                                                [--name "Demo Student"] [--role STUDENT|PARENT]
 *                                                [--grade grade7] [--dry-run]
 *
 * Why this exists
 * ───────────────
 * Once sales are open, a student or parent account needs a membership to use
 * the student portal, and sees only its own grade. Demo, review and staff
 * accounts should see everything. Each account named here gets full access:
 * the whole site without paying (Ultra, IntelliaPlay, no daily limits, as an
 * administrator gets it) and a grade picker in the header to move between
 * every grade. It is the same switch as Admin → Students → Edit → "Full
 * access", where it can also be turned off.
 *
 * What it does per email
 * ──────────────────────
 *   • no account: creates one (same rules as /admin/users: verified email and a
 *     learner profile, starting in --grade or Grade 1) with a random password,
 *     printed once at the end;
 *   • an existing student or parent account: keeps its password and grade and
 *     turns full access on;
 *   • a deactivated account, or a teacher/editor/admin account: skipped (staff
 *     roles never need a membership).
 *
 * It is safe to re-run. Accounts it made before full access existed got
 * complimentary grants instead; those stay listed at /admin/memberships.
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
const GRADE = (args("--grade")[0] ?? "grade1").trim().toLowerCase();
const DRY_RUN = has("--dry-run");

const ACTOR = "script:create-full-access-accounts";
const LEARNER_ROLES = ["STUDENT", "PARENT"];
const SALT_ROUNDS = 12; // src/lib/auth/hash.ts

/** Meets the site's password rules: 8+ characters, a letter, a number, a symbol. */
function randomPassword() {
  return `Ia-${crypto.randomBytes(9).toString("base64url")}-${crypto.randomInt(10, 100)}`;
}

/** Best effort, like recordAudit in src/lib/audit.ts: a failed audit row never undoes the change. */
async function audit(action, entityId, summary, after) {
  try {
    await db.auditLog.create({ data: { actorEmail: ACTOR, action, entityType: "User", entityId, summary, after } });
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
    // Same learner profile as an account created at /admin/users, with full access.
    await tx.studentProfile.create({
      data: {
        userId: u.id,
        grade: GRADE,
        fullAccess: true,
        xpPoints: 0,
        learningGems: 0,
        streakDays: 1,
        lastActiveDate: new Date(),
      },
    });
    return u;
  });
  await audit("user.create", user.id, `Created ${email} as ${ROLE} with full access (demo account)`, { role: ROLE, grade: GRADE, fullAccess: true });
  return { id: user.id, password };
}

/** Turns full access on for an existing learner; false when it already was. */
async function giveFullAccess(userId, email) {
  const profile = await db.studentProfile.findUnique({ where: { userId }, select: { fullAccess: true } });
  if (profile?.fullAccess === true) return false;
  if (DRY_RUN) return true;
  await db.studentProfile.upsert({
    where: { userId },
    create: { userId, grade: GRADE, fullAccess: true, xpPoints: 0, learningGems: 0, streakDays: 1, lastActiveDate: new Date() },
    update: { fullAccess: true },
  });
  await audit("user.full-access", userId, `Gave ${email} full access (demo account)`, { fullAccess: true });
  return true;
}

async function main() {
  if (EMAILS.length === 0) {
    console.error(
      'Usage: node scripts/create-full-access-accounts.mjs --email a@example.com [--email b@example.com] [--name "Name"] [--role STUDENT|PARENT] [--grade grade7] [--dry-run]'
    );
    process.exit(1);
  }
  const invalid = EMAILS.filter((e) => !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(e));
  if (invalid.length) throw new Error(`Not an email address: ${invalid.join(", ")}`);
  if (!LEARNER_ROLES.includes(ROLE)) throw new Error(`--role must be STUDENT or PARENT, not ${ROLE}.`);
  if (!/^grade([1-9]|1[0-2])$/.test(GRADE)) throw new Error(`--grade must be grade1 to grade12, not ${GRADE}.`);
  if (DRY_RUN) log("dry run: nothing will be written");

  const results = [];
  for (const [i, email] of EMAILS.entries()) {
    const name = NAMES[i]?.trim() || (EMAILS.length > 1 ? `Demo Student ${i + 1}` : "Demo Student");
    const user = await db.user.findUnique({ where: { email }, select: { id: true, role: true, deletedAt: true } });

    if (user?.deletedAt) {
      results.push({ email, status: "skipped: deactivated, restore it at /admin/users first" });
      continue;
    }
    if (user && !LEARNER_ROLES.includes(user.role)) {
      results.push({ email, status: `skipped: ${user.role} accounts never need a membership` });
      continue;
    }

    if (!user) {
      const created = DRY_RUN ? null : await createAccount(email, name);
      results.push({ email, status: `${DRY_RUN ? "would create" : "created"} as ${ROLE} with full access`, password: created?.password });
      continue;
    }

    const changed = await giveFullAccess(user.id, email);
    results.push({
      email,
      status: changed
        ? `existing ${user.role} account, ${DRY_RUN ? "would get" : "now has"} full access`
        : `existing ${user.role} account, already has full access`,
    });
  }

  for (const r of results) {
    log(`${r.email}: ${r.status}`);
    if (r.password) log(`  password: ${r.password}   (shown once; the owner can change it after signing in)`);
  }
  log("turn full access off at Admin → Students → Edit");
}

main()
  .catch((err) => {
    console.error(`[full-access] failed: ${err.message}`);
    process.exitCode = 1;
  })
  .finally(() => db.$disconnect());
