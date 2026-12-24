import { describe, expect, it } from "vitest";
import { createFakeDb } from "@/lib/adaptive/test-support/fake-db";
import { claimMission, missionStatuses, type MissionDb } from "./missions";

// Thursday 19 November 2026, 10:00 UTC (the week started Monday the 16th).
const NOW = new Date("2026-11-19T10:00:00.000Z");
const HOUR = 3_600_000;

function setup({ streakDays = 1 } = {}) {
  const fake = createFakeDb();
  fake.table("studentProfile").push({ id: "p1", userId: "kid", xpPoints: 100, learningGems: 0, streakDays });
  const done = (lessonId: string, at: Date) =>
    fake.table("completedActivity").push({ id: lessonId, userId: "kid", lessonId, activityType: "video", completedAt: at });
  return { fake, db: fake.db as unknown as MissionDb, done };
}

describe("missions", () => {
  it("count real activity: today's for the daily mission, this week's for the weekly one", async () => {
    const { db, done } = setup({ streakDays: 3 });
    done("a", new Date(NOW.getTime() - HOUR)); // today
    done("b", new Date("2026-11-16T08:00:00.000Z")); // Monday, this week
    done("c", new Date("2026-11-14T08:00:00.000Z")); // last week

    const byId = Object.fromEntries((await missionStatuses(db, "kid", NOW)).map((m) => [m.id, m]));
    expect(byId["mission-lesson"]).toMatchObject({ progress: 1, target: 2, claimed: false, resetsAt: "2026-11-20T00:00:00.000Z" });
    expect(byId["mission-practice"]).toMatchObject({ progress: 2, target: 5, resetsAt: "2026-11-23T00:00:00.000Z" });
    expect(byId["mission-streak"]).toMatchObject({ progress: 3, target: 7 });
  });

  it("pay a finished mission's XP once per period, with a notification", async () => {
    const { db, fake, done } = setup();
    done("a", new Date(NOW.getTime() - HOUR));
    await expect(claimMission(db, "kid", "mission-lesson", NOW)).rejects.toMatchObject({ status: 409, message: /1 of 2/ });

    done("b", new Date(NOW.getTime() - 2 * HOUR));
    expect(await claimMission(db, "kid", "mission-lesson", NOW)).toEqual({ xpAwarded: 60, xpTotal: 160 });
    expect(fake.table("notification")).toEqual([expect.objectContaining({ userId: "kid", title: "Mission complete: +60 XP" })]);

    await expect(claimMission(db, "kid", "mission-lesson", NOW)).rejects.toMatchObject({ status: 409, message: /tomorrow/ });
    expect(fake.table("studentProfile")[0].xpPoints).toBe(160);
    expect((await missionStatuses(db, "kid", NOW)).find((m) => m.id === "mission-lesson")?.claimed).toBe(true);

    // The next day it is a new mission, and yesterday's activities no longer count.
    const tomorrow = new Date(NOW.getTime() + 24 * HOUR);
    await expect(claimMission(db, "kid", "mission-lesson", tomorrow)).rejects.toMatchObject({ message: /0 of 2/ });
  });

  it("refuse a second claim sent at the same moment, and unknown missions", async () => {
    const { db, fake } = setup({ streakDays: 7 });
    const results = await Promise.allSettled([
      claimMission(db, "kid", "mission-streak", NOW),
      claimMission(db, "kid", "mission-streak", NOW),
    ]);
    expect(results.filter((r) => r.status === "fulfilled")).toHaveLength(1);
    expect(fake.table("studentProfile")[0].xpPoints).toBe(200);
    await expect(claimMission(db, "kid", "mission-gold", NOW)).rejects.toMatchObject({ status: 404 });
  });
});
