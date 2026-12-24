/**
 * update-curriculum-cloudfront.mjs
 *
 * Scans every grade's curriculum.json and replaces Vercel lesson URLs with
 * the equivalent CloudFront URL for any lesson repo that has been deployed
 * to the lessons S3 bucket.
 *
 * Strategy:
 *   1. For every topic in every curriculum, extract the current lesson URL
 *      (from vercelLink / actionCards.architecture / heroSlide.ctaUrl).
 *   2. Try to match it to a deployed repo by:
 *      a. Exact slug match   — topic.id === repoName  (e.g. "g8-similarity-applications")
 *      b. URL hostname match — the vercel subdomain contains the repo name
 *      c. Title slug match   — slugify(topic.title) === repoName
 *   3. When a match is found, replace every Vercel URL with the CloudFront URL.
 *   4. Write the updated curriculum.json back to disk.
 *
 * Usage:
 *   node scripts/update-curriculum-cloudfront.mjs [--dry-run]
 *
 * --dry-run prints what would change without writing any files.
 */

import { readFileSync, writeFileSync, readdirSync, existsSync } from "fs";
import { join, dirname } from "path";
import { fileURLToPath } from "url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = join(__dirname, "..");

// ─── Config ───────────────────────────────────────────────────────────────────

const CLOUDFRONT_BASE = "https://d423jcr86hgq5.cloudfront.net";
const GRADES_DIR = join(ROOT, "apps/backend/src/data/grades");
const REPO_NAMES_FILE = join(ROOT, "lesson-repo-names.txt");
const DRY_RUN = process.argv.includes("--dry-run");

if (DRY_RUN) console.log("🔍 DRY RUN — no files will be written\n");

// ─── Load deployed repo names ─────────────────────────────────────────────────

const repoNames = readFileSync(REPO_NAMES_FILE, "utf8")
  .split("\n")
  .map((l) => l.trim())
  .filter(Boolean);

console.log(`📦 Loaded ${repoNames.length} deployed lesson repos\n`);

// Build a lookup: lowercase slug → original repo name
const repoBySlug = new Map(repoNames.map((r) => [r.toLowerCase(), r]));

// ─── Helpers ──────────────────────────────────────────────────────────────────

/** Convert a title like "Counting Numbers Up To 100" → "counting-numbers-up-to-100" */
function slugify(str) {
  return String(str ?? "")
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

/** Extract the hostname slug from a Vercel URL like https://number-counting-gamma.vercel.app/ */
function vercelSubdomain(url) {
  try {
    const host = new URL(url).hostname; // e.g. "number-counting-gamma.vercel.app"
    return host.replace(/\.vercel\.app$/, "").toLowerCase();
  } catch {
    return null;
  }
}

/** Returns true if the URL is a Vercel app URL */
function isVercelUrl(url) {
  if (typeof url !== "string" || !url) return false;
  try {
    return new URL(url).hostname.endsWith(".vercel.app");
  } catch {
    return false;
  }
}

/** Returns true if the URL already points to our CloudFront distribution */
function isOurCloudFront(url) {
  if (typeof url !== "string" || !url) return false;
  return url.startsWith(CLOUDFRONT_BASE);
}

/**
 * Find which deployed repo this topic's lesson URL belongs to.
 * Returns the repo name or null if no match.
 */
function findRepo(topic) {
  const url = topic.vercelLink || topic.actionCards?.architecture || "";
  const topicId = (topic.id ?? "").toLowerCase();
  const titleSlug = slugify(topic.title);

  // 1. Direct topic id match
  if (repoBySlug.has(topicId)) return repoBySlug.get(topicId);

  // 2. URL hostname contains repo name (Vercel subdomain approach)
  const subdomain = vercelSubdomain(url);
  if (subdomain) {
    // Try exact match first
    if (repoBySlug.has(subdomain)) return repoBySlug.get(subdomain);
    // Try partial match — subdomain may have suffixes like "-gamma", "-beta"
    for (const [slug, repo] of repoBySlug) {
      if (subdomain.startsWith(slug) || slug.startsWith(subdomain)) {
        return repo;
      }
    }
    // Try matching individual words from the subdomain
    const subWords = subdomain.split("-").filter((w) => w.length > 2);
    for (const [slug, repo] of repoBySlug) {
      const slugWords = slug.split("-").filter((w) => w.length > 2);
      const matches = subWords.filter((w) => slugWords.includes(w)).length;
      if (matches >= 2 && matches >= Math.min(subWords.length, slugWords.length) - 1) {
        return repo;
      }
    }
  }

  // 3. Title slug match
  if (repoBySlug.has(titleSlug)) return repoBySlug.get(titleSlug);

  // 4. Partial title slug match (title slug starts with or is contained in repo name)
  for (const [slug, repo] of repoBySlug) {
    if (titleSlug.startsWith(slug) || slug.startsWith(titleSlug)) {
      if (Math.abs(titleSlug.length - slug.length) <= 5) return repo;
    }
  }

  return null;
}

/** Build the CloudFront URL for a repo */
function cloudFrontUrl(repoName) {
  return `${CLOUDFRONT_BASE}/${repoName}/`;
}

/** Replace a URL if it's a Vercel URL for the matched repo */
function replaceUrl(url, cfUrl) {
  if (!url || typeof url !== "string") return url;
  if (isOurCloudFront(url)) return url; // already updated
  if (isVercelUrl(url)) return cfUrl;
  return url;
}

/**
 * Update all Vercel URLs in a topic object to the CloudFront equivalent.
 * Modifies the topic in-place and returns true if anything changed.
 */
function updateTopic(topic, cfUrl) {
  let changed = false;

  // vercelLink
  if (isVercelUrl(topic.vercelLink)) {
    topic.vercelLink = cfUrl;
    changed = true;
  }

  // actionCards.architecture
  if (topic.actionCards) {
    if (isVercelUrl(topic.actionCards.architecture)) {
      topic.actionCards.architecture = cfUrl;
      changed = true;
    }
  }

  // heroSlide.ctaUrl
  if (topic.heroSlide) {
    if (isVercelUrl(topic.heroSlide.ctaUrl)) {
      topic.heroSlide.ctaUrl = cfUrl;
      changed = true;
    }
  }

  return changed;
}

// ─── Main ─────────────────────────────────────────────────────────────────────

let totalUpdated = 0;
let totalTopics = 0;
let totalMatched = 0;
let totalUnmatched = 0;
const unmatchedTopics = [];

const grades = readdirSync(GRADES_DIR).filter((d) =>
  existsSync(join(GRADES_DIR, d, "curriculum.json"))
);

for (const grade of grades.sort()) {
  const filePath = join(GRADES_DIR, grade, "curriculum.json");
  const raw = readFileSync(filePath, "utf8");
  const curriculum = JSON.parse(raw);

  let gradeChanged = 0;

  // Collect all topics: chapters + standalone
  const allTopics = [
    ...(curriculum.chapters ?? []).flatMap((ch) => ch.topics ?? []),
    ...(curriculum.standaloneTopics ?? []),
  ];

  // Also check activeTopic
  if (curriculum.activeTopic) allTopics.push(curriculum.activeTopic);

  for (const topic of allTopics) {
    if (!topic) continue;
    totalTopics++;

    const hasLesson =
      isVercelUrl(topic.vercelLink) ||
      isVercelUrl(topic.actionCards?.architecture) ||
      isOurCloudFront(topic.vercelLink) ||
      isOurCloudFront(topic.actionCards?.architecture);

    if (!hasLesson) continue; // topic has no lesson URL at all

    // Already on CloudFront
    if (
      isOurCloudFront(topic.vercelLink) &&
      isOurCloudFront(topic.actionCards?.architecture)
    ) {
      totalMatched++;
      continue;
    }

    const repo = findRepo(topic);

    if (!repo) {
      totalUnmatched++;
      unmatchedTopics.push({
        grade,
        id: topic.id,
        title: topic.title,
        url: topic.vercelLink || topic.actionCards?.architecture,
      });
      continue;
    }

    const cfUrl = cloudFrontUrl(repo);
    const changed = updateTopic(topic, cfUrl);

    if (changed) {
      gradeChanged++;
      totalMatched++;
      if (DRY_RUN) {
        console.log(
          `  ✓ [${grade}] "${topic.title}" (${topic.id})\n` +
          `      → ${cfUrl}`
        );
      }
    }
  }

  // Also update activeTopic in-place if it's a separate object reference
  if (curriculum.activeTopic) {
    const repo = findRepo(curriculum.activeTopic);
    if (repo) updateTopic(curriculum.activeTopic, cloudFrontUrl(repo));
  }

  if (gradeChanged > 0) {
    totalUpdated += gradeChanged;
    if (!DRY_RUN) {
      writeFileSync(filePath, JSON.stringify(curriculum, null, 2) + "\n", "utf8");
      console.log(`✅ ${grade}: updated ${gradeChanged} topic(s)`);
    } else {
      console.log(`📋 ${grade}: would update ${gradeChanged} topic(s)`);
    }
  } else {
    console.log(`⏭  ${grade}: nothing to update`);
  }
}

// ─── Summary ──────────────────────────────────────────────────────────────────

console.log("\n" + "=".repeat(60));
console.log(`Total topics scanned : ${totalTopics}`);
console.log(`Matched & updated    : ${totalUpdated}`);
console.log(`Already on CloudFront: ${totalMatched - totalUpdated}`);
console.log(`No repo match found  : ${totalUnmatched}`);
console.log("=".repeat(60));

if (unmatchedTopics.length > 0) {
  console.log("\n⚠️  Topics with Vercel URLs that could NOT be matched to a repo:");
  console.log("   (These still point to Vercel — update manually in the editor)\n");
  for (const t of unmatchedTopics) {
    console.log(`  [${t.grade}] "${t.title}" (id: ${t.id})`);
    console.log(`           ${t.url}`);
  }
}

if (!DRY_RUN && totalUpdated > 0) {
  console.log(`\n✅ Done. ${totalUpdated} topics updated across all grades.`);
  console.log("   Commit apps/backend/src/data/grades/ and push to deploy.\n");
}
