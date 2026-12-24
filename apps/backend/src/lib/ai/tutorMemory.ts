import type { AiTutorApplicationStatus } from "@intellia360/shared/types/api/aiTutor";
import type { VerifiedHistoryTurn } from "./pythonTutorClient";

/**
 * Server-managed bounded conversation memory for the student AI Tutor.
 *
 * Isolation & security guarantees:
 * - Every bucket is strictly keyed by `(userId, verifiedGrade, conversationId)`.
 * - Browser-supplied `conversationHistory` is never trusted or ingested; only verified
 *   server-observed `"success"` and `"conversational_response"` turns are stored.
 * - Inline citation tags (`[S1]`, `[S2]`, ...) are stripped from stored assistant text
 *   so prior turns are never mistaken for grounded curriculum evidence.
 * - Any grade change or reset clears prior memory and bumps the bucket epoch so slow
 *   or concurrent stale responses cannot pollute a new conversation or grade.
 *
 * Storage persistence & AWS multi-instance architecture note:
 * - Current implementation uses a bounded process-local Map (`MAX_MEMORY_BUCKETS = 500`,
 *   `CONVERSATION_TTL_MS = 30m`) with zero additional local infrastructure.
 * - In single-instance deployments / local dev, memory persists across requests for active
 *   sessions until TTL expiration or server restart.
 * - For multi-instance AWS deployments (multiple ECS tasks / EC2 instances behind an ALB
 *   without sticky sessions), replace the Map backing with a shared Redis / ElastiCache or
 *   MongoDB/Prisma TTL store keyed by `(userId, verifiedGrade, conversationId)` using atomic
 *   epoch/revision checks so follow-ups and resets synchronize across all backend instances.
 */

export const MAX_EXCHANGES_PER_CONVERSATION = 3;
export const MAX_TURN_CHARS = 1000;
export const MAX_TOTAL_HISTORY_CHARS = 4000;
export const MAX_MEMORY_BUCKETS = 500;
export const CONVERSATION_TTL_MS = 30 * 60 * 1000;
export const DEFAULT_CONVERSATION_ID = "default";

const CONVERSATION_ID_RE = /^[A-Za-z0-9_-]{8,64}$/;
const INLINE_CITATION_MARKER_RE = /\s*\[S\d+\]/g;

export interface StoredExchange {
  userText: string;
  assistantText: string;
}

interface ConversationBucket {
  userId: string;
  verifiedGrade: string;
  conversationId: string;
  epoch: number;
  seq: number;
  updatedAt: number;
  expiresAt: number;
  exchanges: StoredExchange[];
}

interface TutorMemoryRegistry {
  buckets: Map<string, ConversationBucket>;
  activeGradeByUser: Map<string, string>;
  nextEpoch: number;
}

export interface TutorMemorySnapshot {
  key: string;
  userId: string;
  verifiedGrade: string;
  conversationId: string;
  epoch: number;
  seq: number;
  history: VerifiedHistoryTurn[];
}

const GLOBAL_KEY = "__intelliaTutorMemoryRegistry";

function getRegistry(): TutorMemoryRegistry {
  const g = globalThis as typeof globalThis & { [GLOBAL_KEY]?: TutorMemoryRegistry };
  if (!g[GLOBAL_KEY]) {
    g[GLOBAL_KEY] = {
      buckets: new Map(),
      activeGradeByUser: new Map(),
      nextEpoch: 1,
    };
  }
  return g[GLOBAL_KEY];
}

function makeBucketKey(userId: string, verifiedGrade: string, conversationId: string): string {
  return `${userId}::${verifiedGrade}::${conversationId}`;
}

export function normalizeConversationId(raw: string | null | undefined): string {
  if (typeof raw !== "string") {
    return DEFAULT_CONVERSATION_ID;
  }
  const trimmed = raw.trim();
  if (!trimmed) {
    return DEFAULT_CONVERSATION_ID;
  }
  return CONVERSATION_ID_RE.test(trimmed) ? trimmed : DEFAULT_CONVERSATION_ID;
}

function sanitizeStoredText(text: string): string {
  return text
    .replace(INLINE_CITATION_MARKER_RE, "")
    .replace(/\x00/g, "")
    .trim()
    .slice(0, MAX_TURN_CHARS);
}

function buildBoundedHistoryTurns(exchanges: StoredExchange[]): VerifiedHistoryTurn[] {
  const recent = exchanges.slice(-MAX_EXCHANGES_PER_CONVERSATION);
  const kept: VerifiedHistoryTurn[][] = [];

  for (const ex of recent) {
    const userContent = sanitizeStoredText(ex.userText);
    const assistantContent = sanitizeStoredText(ex.assistantText);
    if (!userContent || !assistantContent) continue;
    kept.push([
      { role: "user", content: userContent },
      { role: "assistant", content: assistantContent },
    ]);
  }

  while (kept.length > 0) {
    const totalChars = kept.reduce(
      (sum, pair) => sum + pair[0].content.length + pair[1].content.length,
      0
    );
    if (totalChars <= MAX_TOTAL_HISTORY_CHARS) break;
    kept.shift();
  }

  return kept.flat();
}

function pruneRegistry(reg: TutorMemoryRegistry, now: number): void {
  for (const [key, bucket] of reg.buckets.entries()) {
    if (bucket.expiresAt <= now) {
      reg.buckets.delete(key);
    }
  }
  while (reg.buckets.size > MAX_MEMORY_BUCKETS) {
    const oldestKey = reg.buckets.keys().next().value;
    if (typeof oldestKey !== "string") break;
    reg.buckets.delete(oldestKey);
  }
}

function touchBucket(reg: TutorMemoryRegistry, key: string, bucket: ConversationBucket): void {
  reg.buckets.delete(key);
  reg.buckets.set(key, bucket);
}

/**
 * Capture a snapshot of the verified student+grade+conversation history right before
 * invoking the Python AI Tutor. Automatically clears prior memory if the student's
 * verified grade has changed since their previous tutor call.
 */
export function captureTutorMemorySnapshot(params: {
  userId: string;
  verifiedGrade: string;
  conversationId?: string | null;
  now?: number;
}): TutorMemorySnapshot {
  const now = params.now ?? Date.now();
  const reg = getRegistry();
  pruneRegistry(reg, now);

  const priorGrade = reg.activeGradeByUser.get(params.userId);
  if (priorGrade && priorGrade !== params.verifiedGrade) {
    clearTutorMemoryForStudent(params.userId);
  }
  reg.activeGradeByUser.set(params.userId, params.verifiedGrade);

  const conversationId = normalizeConversationId(params.conversationId);
  const key = makeBucketKey(params.userId, params.verifiedGrade, conversationId);
  let bucket = reg.buckets.get(key);

  if (!bucket || bucket.expiresAt <= now) {
    bucket = {
      userId: params.userId,
      verifiedGrade: params.verifiedGrade,
      conversationId,
      epoch: reg.nextEpoch++,
      seq: 0,
      updatedAt: now,
      expiresAt: now + CONVERSATION_TTL_MS,
      exchanges: [],
    };
  } else {
    bucket.updatedAt = now;
    bucket.expiresAt = now + CONVERSATION_TTL_MS;
  }

  touchBucket(reg, key, bucket);
  pruneRegistry(reg, now);

  return {
    key,
    userId: params.userId,
    verifiedGrade: params.verifiedGrade,
    conversationId,
    epoch: bucket.epoch,
    seq: bucket.seq,
    history: buildBoundedHistoryTurns(bucket.exchanges),
  };
}

/**
 * Persist a completed question-answer exchange only if:
 * 1) Python status is `"success"` or `"conversational_response"`
 * 2) The student's active grade has not changed
 * 3) The conversation bucket has not been reset (`epoch` matches) or superseded (`seq` matches)
 */
export function commitTutorMemoryExchange(
  snapshot: TutorMemorySnapshot,
  params: {
    question: string;
    answer: string;
    status: AiTutorApplicationStatus;
    now?: number;
  }
): { committed: boolean; exchangeCount: number } {
  if (params.status !== "success" && params.status !== "conversational_response") {
    return { committed: false, exchangeCount: 0 };
  }

  const now = params.now ?? Date.now();
  const reg = getRegistry();
  if (reg.activeGradeByUser.get(snapshot.userId) !== snapshot.verifiedGrade) {
    return { committed: false, exchangeCount: 0 };
  }

  const bucket = reg.buckets.get(snapshot.key);
  if (!bucket || bucket.expiresAt <= now) {
    return { committed: false, exchangeCount: 0 };
  }
  if (bucket.epoch !== snapshot.epoch || bucket.seq !== snapshot.seq) {
    return { committed: false, exchangeCount: 0 };
  }

  const userText = sanitizeStoredText(params.question);
  const assistantText = sanitizeStoredText(params.answer);
  if (!userText || !assistantText) {
    return { committed: false, exchangeCount: bucket.exchanges.length };
  }

  bucket.exchanges = [...bucket.exchanges, { userText, assistantText }].slice(
    -MAX_EXCHANGES_PER_CONVERSATION
  );
  // Ensure total serialized history stays within Python & client bounds by keeping complete pairs.
  while (bucket.exchanges.length > 0) {
    const totalChars = bucket.exchanges.reduce(
      (sum, ex) => sum + ex.userText.length + ex.assistantText.length,
      0
    );
    if (totalChars <= MAX_TOTAL_HISTORY_CHARS) break;
    bucket.exchanges.shift();
  }

  bucket.seq += 1;
  bucket.updatedAt = now;
  bucket.expiresAt = now + CONVERSATION_TTL_MS;
  touchBucket(reg, snapshot.key, bucket);

  return { committed: true, exchangeCount: bucket.exchanges.length };
}

/**
 * Reset server-side tutor conversation memory for an authenticated student.
 * Replaces the target bucket's epoch (or clears all grade buckets when no specific ID is sent)
 * so any slower in-flight request from before the reset cannot commit stale turns.
 */
export function resetTutorConversationMemory(params: {
  userId: string;
  verifiedGrade: string;
  conversationId?: string | null;
  now?: number;
}): { clearedCount: number; conversationId: string } {
  const now = params.now ?? Date.now();
  const reg = getRegistry();
  pruneRegistry(reg, now);

  const rawId = typeof params.conversationId === "string" ? params.conversationId.trim() : "";
  const normalizedId = normalizeConversationId(rawId);

  let clearedCount = 0;
  if (rawId) {
    const key = makeBucketKey(params.userId, params.verifiedGrade, normalizedId);
    if (reg.buckets.has(key)) {
      clearedCount = 1;
    }
    reg.buckets.set(key, {
      userId: params.userId,
      verifiedGrade: params.verifiedGrade,
      conversationId: normalizedId,
      epoch: reg.nextEpoch++,
      seq: 0,
      updatedAt: now,
      expiresAt: now + CONVERSATION_TTL_MS,
      exchanges: [],
    });
  } else {
    for (const [key, bucket] of reg.buckets.entries()) {
      if (bucket.userId === params.userId && bucket.verifiedGrade === params.verifiedGrade) {
        reg.buckets.delete(key);
        clearedCount += 1;
      }
    }
    reg.nextEpoch += 1;
  }

  return { clearedCount, conversationId: normalizedId };
}

/** Clear all tutor memory across all grades and conversations for a student (e.g., on grade change). */
export function clearTutorMemoryForStudent(userId: string): number {
  const reg = getRegistry();
  let removed = 0;
  for (const [key, bucket] of reg.buckets.entries()) {
    if (bucket.userId === userId) {
      reg.buckets.delete(key);
      removed += 1;
    }
  }
  reg.activeGradeByUser.delete(userId);
  reg.nextEpoch += 1;
  return removed;
}

/** Test-only helper for inspecting bucket count and resetting memory cleanly between unit tests. */
export function resetAllTutorMemoryForTests(): void {
  const reg = getRegistry();
  reg.buckets.clear();
  reg.activeGradeByUser.clear();
  reg.nextEpoch = 1;
}

export function getTutorMemoryBucketCountForTests(): number {
  return getRegistry().buckets.size;
}
