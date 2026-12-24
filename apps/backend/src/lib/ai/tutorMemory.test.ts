import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  captureTutorMemorySnapshot,
  clearTutorMemoryForStudent,
  commitTutorMemoryExchange,
  CONVERSATION_TTL_MS,
  getTutorMemoryBucketCountForTests,
  MAX_MEMORY_BUCKETS,
  resetAllTutorMemoryForTests,
  resetTutorConversationMemory,
} from "./tutorMemory";

describe("tutorMemory", () => {
  beforeEach(() => {
    resetAllTutorMemoryForTests();
  });

  afterEach(() => {
    resetAllTutorMemoryForTests();
  });

  it("retains at most the previous three complete question-answer exchanges and strips citations", () => {
    const t0 = 1_000_000;
    for (let i = 1; i <= 4; i++) {
      const snap = captureTutorMemorySnapshot({
        userId: "student-1",
        verifiedGrade: "grade1",
        conversationId: "conv_alpha1",
        now: t0 + i * 100,
      });
      if (i === 4) {
        // Turn 4 receives exchanges 1, 2, 3 (6 messages) cleanly with citation markers removed
        expect(snap.history).toEqual([
          { role: "user", content: "Q1" },
          { role: "assistant", content: "A1" },
          { role: "user", content: "Q2" },
          { role: "assistant", content: "A2" },
          { role: "user", content: "Q3" },
          { role: "assistant", content: "A3" },
        ]);
      }
      const res = commitTutorMemoryExchange(snap, {
        question: `Q${i}`,
        answer: `A${i} [S1] [S2]`,
        status: "success",
        now: t0 + i * 100 + 10,
      });
      expect(res.committed).toBe(true);
    }

    const turn5 = captureTutorMemorySnapshot({
      userId: "student-1",
      verifiedGrade: "grade1",
      conversationId: "conv_alpha1",
      now: t0 + 1000,
    });
    expect(turn5.history).toEqual([
      { role: "user", content: "Q2" },
      { role: "assistant", content: "A2" },
      { role: "user", content: "Q3" },
      { role: "assistant", content: "A3" },
      { role: "user", content: "Q4" },
      { role: "assistant", content: "A4" },
    ]);
  });

  it("isolates memory by student, verified grade, and conversationId", () => {
    const s1g1 = captureTutorMemorySnapshot({
      userId: "student-1",
      verifiedGrade: "grade1",
      conversationId: "conv_one11",
    });
    commitTutorMemoryExchange(s1g1, {
      question: "What is 5 + 3?",
      answer: "5 + 3 = 8 [S1]",
      status: "success",
    });

    const s2g1 = captureTutorMemorySnapshot({
      userId: "student-2",
      verifiedGrade: "grade1",
      conversationId: "conv_one11",
    });
    expect(s2g1.history).toEqual([]);

    const s1g1OtherConv = captureTutorMemorySnapshot({
      userId: "student-1",
      verifiedGrade: "grade1",
      conversationId: "conv_two22",
    });
    expect(s1g1OtherConv.history).toEqual([]);

    // Switching grade for the same student automatically clears prior memory
    const s1g2 = captureTutorMemorySnapshot({
      userId: "student-1",
      verifiedGrade: "grade2",
      conversationId: "conv_one11",
    });
    expect(s1g2.history).toEqual([]);
  });

  it("ignores non-answered statuses, enforces reset, and drops stale concurrent commits", () => {
    const snapA = captureTutorMemorySnapshot({
      userId: "student-1",
      verifiedGrade: "grade1",
      conversationId: "conv_race11",
    });
    const snapB = captureTutorMemorySnapshot({
      userId: "student-1",
      verifiedGrade: "grade1",
      conversationId: "conv_race11",
    });

    // Stale/insufficient/refusal statuses are never saved into memory
    expect(
      commitTutorMemoryExchange(snapA, {
        question: "Explain calculus",
        answer: "Not covered in Grade 1.",
        status: "insufficient_context",
      }).committed
    ).toBe(false);

    // Concurrent commit: snapB finishes first -> commits; slower snapA is rejected by seq mismatch
    expect(
      commitTutorMemoryExchange(snapB, {
        question: "What is addition?",
        answer: "Putting parts together [S1]",
        status: "success",
      }).committed
    ).toBe(true);
    expect(
      commitTutorMemoryExchange(snapA, {
        question: "Old question",
        answer: "Stale answer",
        status: "success",
      }).committed
    ).toBe(false);

    // Reset bumps epoch so another in-flight snapshot captured before reset cannot commit after reset
    const preReset = captureTutorMemorySnapshot({
      userId: "student-1",
      verifiedGrade: "grade1",
      conversationId: "conv_race11",
    });
    expect(preReset.history).toHaveLength(2);

    resetTutorConversationMemory({
      userId: "student-1",
      verifiedGrade: "grade1",
      conversationId: "conv_race11",
    });

    expect(
      commitTutorMemoryExchange(preReset, {
        question: "Follow up before reset",
        answer: "Late response after reset",
        status: "success",
      }).committed
    ).toBe(false);

    const postReset = captureTutorMemorySnapshot({
      userId: "student-1",
      verifiedGrade: "grade1",
      conversationId: "conv_race11",
    });
    expect(postReset.history).toEqual([]);
  });

  it("enforces TTL expiration, bounded capacity, and student-wide clear on grade changes", () => {
    const t0 = 5_000_000;
    const snap = captureTutorMemorySnapshot({
      userId: "student-ttl",
      verifiedGrade: "grade1",
      conversationId: "conv_ttl11",
      now: t0,
    });
    commitTutorMemoryExchange(snap, {
      question: "Hi",
      answer: "Hello!",
      status: "conversational_response",
      now: t0 + 10,
    });

    const expired = captureTutorMemorySnapshot({
      userId: "student-ttl",
      verifiedGrade: "grade1",
      conversationId: "conv_ttl11",
      now: t0 + CONVERSATION_TTL_MS + 100,
    });
    expect(expired.history).toEqual([]);

    for (let i = 0; i < MAX_MEMORY_BUCKETS + 25; i++) {
      captureTutorMemorySnapshot({
        userId: `u-${i}`,
        verifiedGrade: "grade1",
        conversationId: "conv_cap11",
        now: t0 + CONVERSATION_TTL_MS + 200 + i,
      });
    }
    expect(getTutorMemoryBucketCountForTests()).toBeLessThanOrEqual(MAX_MEMORY_BUCKETS);

    captureTutorMemorySnapshot({
      userId: "student-grade-switch",
      verifiedGrade: "grade1",
      conversationId: "conv_switch1",
      now: t0 + CONVERSATION_TTL_MS + 1000,
    });
    expect(clearTutorMemoryForStudent("student-grade-switch")).toBeGreaterThanOrEqual(1);
  });
});
