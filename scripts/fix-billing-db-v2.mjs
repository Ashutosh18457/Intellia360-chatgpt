/**
 * fix-billing-db-v2.mjs
 *
 * Restores the db import in files that had it wrongly replaced with billingDb,
 * and ensures billingDb is imported where billing functions are called.
 *
 * The rule is simple:
 * - Files that use db for Prisma operations keep: import { db } from "@/lib/db"
 * - Files that also call billing functions get an ADDITIONAL billingDb import
 * - Billing function calls get their db argument replaced with billingDb
 */
import { readFileSync, writeFileSync, readdirSync, statSync } from "fs";
import { join } from "path";
import { fileURLToPath } from "url";
import { dirname } from "path";

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = join(__dirname, "..");

function walk(dir) {
  const results = [];
  for (const f of readdirSync(dir)) {
    const full = join(dir, f);
    if (statSync(full).isDirectory()) results.push(...walk(full));
    else if (f === "route.ts") results.push(full);
  }
  return results;
}

// Billing-specific functions that need billingDb
const BILLING_FNS = [
  "adminGrants", "adminSubscriptions", "adminPriceBook", "adminPlans",
  "savePlans", "createGrant", "createGrantForAllLearners",
  "adminCancelPurchase", "adminExtendPurchase", "adminChangePurchase",
  "reconcileAll", "revokeGrant", "ensurePriceBook", "activePrices",
  "currentPrices", "catalogPrices", "familyMembers", "purchaseAccess",
  "hasAccess", "memberAccess", "requireMembership", "hasMembership",
  "adminSubscriptions",
].join("|");

const BILLING_FN_RE = new RegExp(`\\b(${BILLING_FNS})\\(`);

const dirs = [
  join(ROOT, "apps/backend/src/app/api"),
];

let total = 0;

for (const dir of dirs) {
  for (const file of walk(dir)) {
    let content = readFileSync(file, "utf8");
    const before = content;

    const hasBillingDbImport = content.includes('from "@/lib/billing/deps"') &&
      content.includes("billingDb");
    const hasDbImport = content.includes('import { db }') &&
      content.includes('from "@/lib/db"');
    const hasBillingDbOnlyImport = content.includes('import { billingDb } from "@/lib/billing/deps"') &&
      !content.includes('import { db }');

    // Case 1: db import was replaced with billingDb but file still uses bare 'db'
    // Restore db import and add billingDb as additional import
    if (hasBillingDbOnlyImport && /\bdb\b/.test(content.replace(/billingDb/g, ""))) {
      content = content.replace(
        'import { billingDb } from "@/lib/billing/deps";',
        'import { db } from "@/lib/db";\nimport { billingDb } from "@/lib/billing/deps";'
      );
    }

    // Case 2: file has db import but calls billing functions with db — add billingDb and fix calls
    if (!hasBillingDbOnlyImport && !hasBillingDbImport && BILLING_FN_RE.test(content)) {
      if (hasDbImport) {
        content = content.replace(
          'import { db } from "@/lib/db";',
          'import { db } from "@/lib/db";\nimport { billingDb } from "@/lib/billing/deps";'
        );
      }
    }

    // Replace billing function calls that still pass db
    const billingFnRe = new RegExp(`\\b(${BILLING_FNS})\\(db\\b`, "g");
    content = content.replace(billingFnRe, "$1(billingDb");

    if (content !== before) {
      writeFileSync(file, content, "utf8");
      const rel = file.replace(ROOT, "").replace(/^[/\\]/, "");
      console.log("Fixed:", rel);
      total++;
    }
  }
}

console.log(`\nTotal files fixed: ${total}`);
