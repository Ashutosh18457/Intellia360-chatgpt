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

const dirs = [
  join(ROOT, "apps/backend/src/app/api/admin/billing"),
  join(ROOT, "apps/backend/src/app/api/billing"),
  join(ROOT, "apps/backend/src/app/api/admin"),
  join(ROOT, "apps/backend/src/app/api/student"),
  join(ROOT, "apps/backend/src/app/api/auth"),
];

let total = 0;
for (const dir of dirs) {
  for (const file of walk(dir)) {
    let content = readFileSync(file, "utf8");
    const before = content;

    // Replace import statement — only replace if file uses BOTH db and billing
    // If file uses db for non-billing ops, keep the db import and add billingDb
    const hasBillingCall = /\b(adminGrants|adminSubscriptions|adminPriceBook|adminPlans|savePlans|createGrant|createGrantForAllLearners|adminCancelPurchase|adminExtendPurchase|adminChangePurchase|reconcileAll|revokeGrant|ensurePriceBook|activePrices|currentPrices|catalogPrices|familyMembers|purchaseAccess|hasAccess|memberAccess|requireMembership|hasMembership)\s*\(db\b/.test(before);

    if (hasBillingCall) {
      // Add billingDb import alongside db import
      content = content.replace(
        /import \{ db \} from "@\/lib\/db";/g,
        'import { db } from "@/lib/db";\nimport { billingDb } from "@/lib/billing/deps";'
      );
      // Replace only billing function calls that use db
      content = content.replace(/\b(adminGrants|adminSubscriptions|adminPriceBook|adminPlans|savePlans|createGrant|createGrantForAllLearners|adminCancelPurchase|adminExtendPurchase|adminChangePurchase|reconcileAll|revokeGrant|ensurePriceBook|activePrices|currentPrices|catalogPrices|familyMembers|purchaseAccess|hasAccess|memberAccess|requireMembership|hasMembership)\(db\b/g, "$1(billingDb");
    } else {
      // Safe to fully replace db with billingDb
      content = content.replace(
        /import \{ db \} from "@\/lib\/db";/g,
        'import { billingDb } from "@/lib/billing/deps";'
      );
      content = content.replace(/\(db,\s/g, "(billingDb, ");
      content = content.replace(/\(db\)/g, "(billingDb)");
      content = content.replace(/\b(adminGrants|adminSubscriptions|adminPriceBook|adminPlans|savePlans|createGrant|createGrantForAllLearners|adminCancelPurchase|adminExtendPurchase|adminChangePurchase|reconcileAll|revokeGrant|ensurePriceBook|activePrices|currentPrices|catalogPrices|familyMembers)\(db\b/g, "$1(billingDb");
    }

    if (content !== before) {
      writeFileSync(file, content, "utf8");
      console.log("Fixed:", file.replace(ROOT + "/", "").replace(ROOT + "\\", ""));
      total++;
    }
  }
}
console.log(`Total files fixed: ${total}`);
