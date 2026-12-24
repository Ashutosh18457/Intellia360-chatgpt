/**
 * The missions on the student's Achievements page, checked and paid by the
 * server. Progress is counted from what the student did (completed learning
 * activities, the day streak), never sent by the browser. A claim pays the
 * mission's XP once per period: it is recorded as a MissionProgress row keyed
 * "<mission>:<period start>", so a second claim in the same day or week is
 * refused, also when two arrive at once.
 */
import type { PrismaClient } from "@prisma/client";

export type MissionDb = Pick<PrismaClient, "missionProgress" | "completedActivity" | "studentProfile" | "notification" | "$transaction">;

type Period = "day" | "week";

interface MissionDefinition {
  id: string;
  title: string;
  description: string;
  xp: number;
  target: number;
  period: Period;
  /** activities: learning activities completed this period; streak: the day streak. */
  measure: "activities" | "streak";
}

export const MISSIONS: MissionDefinition[] = [
  {
    id: "mission-lesson",
    title: "Lesson Runner",
    description: "Complete 2 learning activities today.",
    xp: 60,
    target: 2,
    period: "day",
    measure: "activities",
  },
  {
    id: "mission-streak",
    title: "Keep the Flame",
    description: "Reach a 7-day learning streak.",
    xp: 100,
    target: 7,
    period: "week",
    measure: "streak",
  },
  {
    id: "mission-practice",
    title: "Practice Pilot",
    description: "Finish 5 learning activities this week.",
    xp: 80,
    target: 5,
    period: "week",
    measure: "activities",
  },
];

export interface MissionStatus {
  id: string;
  title: string;
  description: string;
  xp: number;
  target: number;
  progress: number;
  claimed: boolean;
  /** When the mission can be done (and claimed) again. */
  resetsAt: string;
}

export class MissionError extends Error {
  constructor(
    message: string,
    readonly status: number
  ) {
    super(message);
    this.name = "MissionError";
  }
}

const DAY_MS = 86_400_000;

/** Start of the period containing `now`, in UTC: midnight, or Monday midnight. */
function periodStart(period: Period, now: Date): Date {
  const day = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()));
  if (period === "day") return day;
  const sinceMonday = (day.getUTCDay() + 6) % 7;
  return new Date(day.getTime() - sinceMonday * DAY_MS);
}

function claimKey(mission: MissionDefinition, now: Date): string {
  return `${mission.id}:${periodStart(mission.period, now).toISOString().slice(0, 10)}`;
}

async function statusOf(db: MissionDb, userId: string, mission: MissionDefinition, streakDays: number, now: Date): Promise<MissionStatus> {
  const start = periodStart(mission.period, now);
  const done =
    mission.measure === "streak"
      ? streakDays
      : await db.completedActivity.count({ where: { userId, completedAt: { gte: start } } });
  const claim = await db.missionProgress.findUnique({
    where: { userId_missionId: { userId, missionId: claimKey(mission, now) } },
    select: { id: true },
  });
  const next = new Date(start.getTime() + (mission.period === "day" ? 1 : 7) * DAY_MS);
  return {
    id: mission.id,
    title: mission.title,
    description: mission.description,
    xp: mission.xp,
    target: mission.target,
    progress: Math.min(done, mission.target),
    claimed: claim !== null,
    resetsAt: next.toISOString(),
  };
}

export async function missionStatuses(db: MissionDb, userId: string, now: Date): Promise<MissionStatus[]> {
  const profile = await db.studentProfile.findUnique({ where: { userId }, select: { streakDays: true } });
  return Promise.all(MISSIONS.map((m) => statusOf(db, userId, m, profile?.streakDays ?? 0, now)));
}

/** Pay a finished mission's XP, once per period. Returns the new XP total. */
export async function claimMission(
  db: MissionDb,
  userId: string,
  missionId: string,
  now: Date
): Promise<{ xpAwarded: number; xpTotal: number }> {
  const mission = MISSIONS.find((m) => m.id === missionId);
  if (!mission) throw new MissionError("Unknown mission.", 404);

  const profile = await db.studentProfile.findUnique({ where: { userId }, select: { streakDays: true } });
  const status = await statusOf(db, userId, mission, profile?.streakDays ?? 0, now);
  const again = mission.period === "day" ? "tomorrow" : "next week";
  if (status.claimed) throw new MissionError(`Already claimed. This mission comes back ${again}.`, 409);
  if (status.progress < mission.target) {
    throw new MissionError(`Not finished yet: ${status.progress} of ${mission.target} done.`, 409);
  }

  try {
    const updated = await db.$transaction(async (tx) => {
      await tx.missionProgress.create({
        data: { userId, missionId: claimKey(mission, now), progress: mission.target, isCompleted: true, completedAt: now },
      });
      const updatedProfile = await tx.studentProfile.update({
        where: { userId },
        data: { xpPoints: { increment: mission.xp } },
        select: { xpPoints: true },
      });
      await tx.notification.create({
        data: {
          userId,
          type: "xp",
          tabCategory: "achievements",
          icon: "🏆",
          iconBg: "rgba(245, 158, 11, 0.12)",
          title: `Mission complete: +${mission.xp} XP`,
          description: `You claimed "${mission.title}". Keep it up!`,
          categoryTag: "Mission",
          actionUrl: "/student/rewards",
          actionText: "See missions →",
          isRead: false,
        },
      });
      return updatedProfile;
    });
    return { xpAwarded: mission.xp, xpTotal: updated.xpPoints };
  } catch (err) {
    // Two claims at once: the unique (userId, missionId) lets only one through.
    if ((err as { code?: string } | null)?.code === "P2002") {
      throw new MissionError(`Already claimed. This mission comes back ${again}.`, 409);
    }
    throw err;
  }
}
