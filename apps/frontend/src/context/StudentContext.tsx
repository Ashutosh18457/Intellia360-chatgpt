"use client";

import React, { createContext, useCallback, useContext, useEffect, useRef, useState, ReactNode } from "react";
import { apiFetch } from "@/lib/api";
import { useAuth } from "@/context/AuthContext";
import { DEFAULT_STUDENT_GRADE, toStudentGrade } from "@intellia360/shared/content/grades";

interface HeroSlide {
  tag?: string;
  subtitle?: string;
  visualizerKey?: string;
  visualizerData?: Record<string, unknown>;
}

interface ActionCards {
  architecture?: string;
  video?: string;
  edunotes?: string;
  practice?: string;
  [key: string]: string | undefined;
}

interface CurriculumTopic {
  id: string;
  title: string;
  status: string;
  icon?: string;
  vercelLink?: string;
  estimatedTime?: string;
  difficulty?: string;
  xpReward?: number;
  gemsReward?: number;
  heroSlide?: HeroSlide;
  actionCards?: ActionCards;
  aiContext?: string;
}

interface CurriculumChapter {
  id: string;
  chapterNumber: number;
  title: string;
  topicsCount: number;
  topics: CurriculumTopic[];
}

interface Curriculum {
  activeTopic: CurriculumTopic | null;
  standaloneTopics: CurriculumTopic[];
  chapters: CurriculumChapter[];
}

/** The parts of GET/PATCH /api/student/me the student screens use. */
export interface StudentProfileData {
  userId?: string;
  name?: string;
  email?: string;
  grade?: string;
  xpPoints?: number;
  learningGems?: number;
  streakDays?: number;
  /** Demo account: the whole site and every grade, switched from the header. */
  fullAccess?: boolean;
}

interface StudentContextType {
  studentName: string;
  studentEmail: string;
  /**
   * The grade on the student's profile: the one picked at sign-up, or the one
   * last saved on the Profile page. Only meaningful once gradeReady is true.
   */
  currentGrade: string;
  /**
   * True once the student's profile grade has loaded (or failed to load).
   * Before that, currentGrade is only the default.
   */
  gradeReady: boolean;
  /**
   * Takes a profile the server returned, e.g. after the Profile page saved it.
   * A new grade reloads that grade's curriculum and progress everywhere.
   */
  applyProfile: (profile: StudentProfileData) => void;
  /** A demo account (full access): may switch between every grade from the header. */
  fullAccess: boolean;
  /**
   * Saves a new grade on the profile, as the Profile page does, and moves every
   * screen to it. Resolves false when the server refused.
   */
  switchGrade: (grade: string) => Promise<boolean>;
  /**
   * Reloads XP, gems and streak from the server. Call it after anything the
   * server rewards (a quiz, a claimed mission), so the header shows the total.
   */
  refreshProfile: () => Promise<void>;
  curriculum: Curriculum | null;
  activeLessonId: string;
  activeLessonData: CurriculumTopic | null;
  setActiveLessonId: (id: string) => void;
  goToNextLesson: () => void;
  goToPrevLesson: () => void;
  xpPoints: number;
  addXp: (points: number) => void;
  learningGems: number;
  addGems: (points: number) => void;
  streakDays: number;
  completedLessons: string[];
  completeLesson: (id: string) => void;
  completedActivities: string[];
  completeActivity: (lessonId: string, activityType: string, xpReward?: number, gemsReward?: number) => void;
  isActivityCompleted: (lessonId: string, activityType: string) => boolean;
  unlockedBadges: string[];
  unlockBadge: (badgeId: string) => void;
}

const StudentContext = createContext<StudentContextType | undefined>(undefined);

/* ── Browser cache ─────────────────────────────────────────────────────────
 * A copy of the student's progress, per account. The server is the source of
 * truth: the cache only fills in what the server does not keep (the lesson
 * last open, badges) and stands in when the server can't be reached. It used
 * to be one "studentProgress" entry shared by everyone on the browser, so the
 * next student to sign in started with the previous one's grade and progress.
 */
const CACHE_PREFIX = "studentProgress:";
const LEGACY_CACHE_KEY = "studentProgress";

interface CachedProgress {
  grade?: string;
  activeLessonId?: string;
  xpPoints?: number;
  learningGems?: number;
  streakDays?: number;
  lastActiveDate?: string;
  completedLessons?: string[];
  completedActivities?: string[];
  unlockedBadges?: string[];
}

function readCache(userId: string): CachedProgress | null {
  try {
    const raw = localStorage.getItem(CACHE_PREFIX + userId);
    const parsed: unknown = raw ? JSON.parse(raw) : null;
    return parsed && typeof parsed === "object" ? (parsed as CachedProgress) : null;
  } catch {
    return null;
  }
}

function writeCache(userId: string, data: CachedProgress) {
  try {
    localStorage.setItem(CACHE_PREFIX + userId, JSON.stringify(data));
  } catch {
    // Storage full or blocked: the server still has everything that matters.
  }
}

function dropLegacyCache() {
  try {
    // Nothing says whose it was, so it cannot be trusted for anyone.
    localStorage.removeItem(LEGACY_CACHE_KEY);
  } catch {
    // Storage unavailable — nothing to clear.
  }
}

const todayKey = () => new Date().toISOString().split("T")[0];

/** Least time between profile re-checks when the student returns to the tab (as AuthContext's session check). */
const PROFILE_RECHECK_MS = 5_000;

/** Daily streak from a cached copy, for when the server's count is unavailable. */
function checkDailyStreak(storedStreak?: number, storedDate?: string): number {
  if (!storedDate || storedDate === todayKey()) return storedStreak || 1;
  const diffDays = Math.round((new Date(todayKey()).getTime() - new Date(storedDate).getTime()) / (1000 * 3600 * 24));
  // Back the next day: +1. Missed a day: start again. A date in the future: keep it.
  if (diffDays === 1) return (storedStreak || 1) + 1;
  if (diffDays > 1) return 1;
  return storedStreak || 1;
}

export const StudentProvider = ({ children }: { children: ReactNode }) => {
  const { user } = useAuth();

  const [studentName, setStudentName] = useState<string>("Student Profile");
  const [studentEmail, setStudentEmail] = useState<string>("");
  const [currentGrade, setCurrentGradeState] = useState<string>(DEFAULT_STUDENT_GRADE);
  const [gradeReady, setGradeReady] = useState<boolean>(false);
  const [fullAccess, setFullAccess] = useState<boolean>(false);
  const [curriculum, setCurriculum] = useState<Curriculum | null>(null);

  const [activeLessonId, setActiveLessonIdState] = useState<string>("");
  const [xpPoints, setXpPoints] = useState<number>(0);
  const [learningGems, setLearningGems] = useState<number>(0);
  const [streakDays, setStreakDays] = useState<number>(1);
  const [completedLessons, setCompletedLessons] = useState<string[]>([]);
  const [completedActivities, setCompletedActivities] = useState<string[]>([]);
  const [unlockedBadges, setUnlockedBadges] = useState<string[]>([]);

  /** The account the state above belongs to; nothing is cached until it is known. */
  const [owner, setOwner] = useState<string | null>(null);
  /** Set when the profile could not be loaded, so the cache stands in for the server. */
  const [profileFailed, setProfileFailed] = useState(false);
  /** The grade the state is for, readable from applyProfile without re-creating it. */
  const gradeRef = useRef<string | null>(null);
  /** The signed-in account, for when the profile can't say whose data this is. */
  const authUserId = useRef<string | null>(null);

  useEffect(() => {
    authUserId.current = user?.id ?? null;
  }, [user?.id]);

  const applyProfile = useCallback((profile: StudentProfileData) => {
    if (profile.name) setStudentName(profile.name);
    if (profile.email) setStudentEmail(profile.email);
    if (typeof profile.xpPoints === "number") setXpPoints(profile.xpPoints);
    if (typeof profile.learningGems === "number") setLearningGems(profile.learningGems);
    if (typeof profile.streakDays === "number") setStreakDays(profile.streakDays);
    if (typeof profile.fullAccess === "boolean") setFullAccess(profile.fullAccess);

    const grade = toStudentGrade(profile.grade);
    if (grade) {
      // The old grade's completed lessons are not this grade's; its own load next.
      if (gradeRef.current && gradeRef.current !== grade) setCompletedLessons([]);
      gradeRef.current = grade;
      setCurrentGradeState(grade);
    }
    setGradeReady(true);
  }, []);

  // The student's profile decides the grade, and with it every screen.
  useEffect(() => {
    let cancelled = false;
    dropLegacyCache();

    (async () => {
      let profile: (StudentProfileData & { userId: string }) | null = null;
      try {
        const res = await apiFetch("/api/student/me", { cache: "no-store" });
        const json = res.ok ? await res.json() : null;
        if (json?.success && json.data?.userId) profile = json.data;
      } catch (err) {
        console.error("Failed to load the student profile", err);
      }
      if (cancelled) return;

      if (!profile) {
        // The server could not be reached: the last copy saved for this
        // account, if the session says whose it is; otherwise the default grade.
        setProfileFailed(true);
        const userId = authUserId.current;
        const cached = userId ? readCache(userId) : null;
        if (userId) setOwner(userId);
        if (cached) {
          if (cached.activeLessonId) setActiveLessonIdState(cached.activeLessonId);
          if (typeof cached.xpPoints === "number") setXpPoints(cached.xpPoints);
          if (typeof cached.learningGems === "number") setLearningGems(cached.learningGems);
          setStreakDays(checkDailyStreak(cached.streakDays, cached.lastActiveDate));
          if (Array.isArray(cached.completedLessons)) setCompletedLessons(cached.completedLessons);
          if (Array.isArray(cached.completedActivities)) setCompletedActivities(cached.completedActivities);
          if (Array.isArray(cached.unlockedBadges)) setUnlockedBadges(cached.unlockedBadges);
        }
        applyProfile({ grade: cached?.grade });
        return;
      }

      const cached = readCache(profile.userId);
      if (cached?.activeLessonId) setActiveLessonIdState(cached.activeLessonId);
      if (Array.isArray(cached?.unlockedBadges)) setUnlockedBadges(cached.unlockedBadges);
      setOwner(profile.userId);
      applyProfile(profile);
    })();

    return () => {
      cancelled = true;
    };
  }, [applyProfile]);

  const switchGrade = useCallback(
    async (grade: string): Promise<boolean> => {
      try {
        const res = await apiFetch("/api/student/me", {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ grade }),
        });
        const json = await res.json().catch(() => null);
        if (!res.ok || !json?.success) return false;
        applyProfile(json.data);
        return true;
      } catch {
        return false;
      }
    },
    [applyProfile]
  );

  const refreshProfile = useCallback(async () => {
    if (!owner) return;
    try {
      const res = await apiFetch("/api/student/me", { cache: "no-store" });
      const json = res.ok ? await res.json() : null;
      // Another account signed in elsewhere is the session guard's business.
      if (json?.success && json.data?.userId === owner) applyProfile(json.data);
    } catch {
      // Offline for now: the next reward or return to the tab tries again.
    }
  }, [owner, applyProfile]);

  // An administrator can change the student's grade while this tab is open.
  // Look again when the student comes back to it, so the new grade reaches
  // every screen without a reload.
  useEffect(() => {
    if (!owner || profileFailed) return;
    let lastCheck = Date.now();

    const recheck = async () => {
      if (document.visibilityState !== "visible" || Date.now() - lastCheck < PROFILE_RECHECK_MS) return;
      lastCheck = Date.now();
      await refreshProfile();
    };

    document.addEventListener("visibilitychange", recheck);
    window.addEventListener("focus", recheck);
    return () => {
      document.removeEventListener("visibilitychange", recheck);
      window.removeEventListener("focus", recheck);
    };
  }, [owner, profileFailed, refreshProfile]);

  // Load the grade's curriculum. The API serves what the editor saved
  // (/api/student/curriculum). The copy bundled at build time comes from the
  // repository, so it lags behind the editor — it is only the fallback for when
  // the API can't be reached. Nothing loads before the profile says which grade
  // the student is in, so another grade's lessons never flash up first.
  useEffect(() => {
    if (!gradeReady) return;
    let cancelled = false;

    async function fromApi(): Promise<Curriculum | null> {
      try {
        const res = await apiFetch(
          `/api/student/curriculum?grade=${encodeURIComponent(currentGrade)}`,
          { cache: "no-store" }
        );
        if (!res.ok) return null;
        const json = await res.json();
        return json?.success && Array.isArray(json.data?.chapters) ? (json.data as Curriculum) : null;
      } catch {
        return null;
      }
    }

    async function fromBundle(): Promise<Curriculum | null> {
      try {
        const data = await import(`../data/grades/${currentGrade}/curriculum.json`);
        return (data.default || data) as Curriculum;
      } catch (err) {
        console.error(`Failed to load curriculum for ${currentGrade}`, err);
        return null;
      }
    }

    (async () => {
      const loaded = (await fromApi()) ?? (await fromBundle());
      if (cancelled) return;
      setCurriculum(loaded);

      // If we don't have an active lesson, or if the current active lesson doesn't exist in the new curriculum, reset it
      const allTopics = (loaded?.chapters ?? []).flatMap((c: CurriculumChapter) => c.topics ?? []);
      if (allTopics.length > 0) {
        setActiveLessonIdState((prev) => {
          if (!prev || !allTopics.find((t: CurriculumTopic) => t.id === prev)) {
            return allTopics[0].id;
          }
          return prev;
        });
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [currentGrade, gradeReady]);

  // The student's progress in their grade, again whenever the grade changes.
  useEffect(() => {
    if (!gradeReady || !owner || profileFailed) return;
    let cancelled = false;

    (async () => {
      try {
        const res = await apiFetch(`/api/student/progress?grade=${encodeURIComponent(currentGrade)}`, { cache: "no-store" });
        const json = res.ok ? await res.json() : null;
        if (cancelled || !json?.success || !json.data) return;
        if (Array.isArray(json.data.completedLessons)) setCompletedLessons(json.data.completedLessons);
        if (Array.isArray(json.data.completedActivities)) setCompletedActivities(json.data.completedActivities);
      } catch (err) {
        console.error("Failed to load student progress", err);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [currentGrade, gradeReady, owner, profileFailed]);

  // Keep this account's copy up to date.
  useEffect(() => {
    if (!owner) return;
    writeCache(owner, {
      grade: currentGrade,
      activeLessonId,
      xpPoints,
      learningGems,
      streakDays,
      lastActiveDate: todayKey(),
      completedLessons,
      completedActivities,
      unlockedBadges,
    });
  }, [owner, currentGrade, activeLessonId, xpPoints, learningGems, streakDays, completedLessons, completedActivities, unlockedBadges]);

  const setActiveLessonId = (id: string) => {
    setActiveLessonIdState(id);
  };

  const addXp = (points: number) => {
    setXpPoints((prev) => prev + points);
  };

  const addGems = (points: number) => {
    setLearningGems((prev) => prev + points);
  };

  const completeLesson = (id: string) => {
    setCompletedLessons((prev) => {
      if (!prev.includes(id)) {
        return [...prev, id];
      }
      return prev;
    });
  };

  const completeActivity = (
    lessonId: string,
    activityType: string,
    xpReward: number = 0,
    gemsReward: number = 0
  ) => {
    if (!lessonId) return;
    const key = `${lessonId}_${activityType}`;

    setCompletedActivities((prev) => {
      if (prev.includes(key)) {
        // Prevent duplicate rewards! Rewards are granted only once per activity.
        return prev;
      }

      if (xpReward > 0) {
        setXpPoints((currentXp) => currentXp + xpReward);
      }
      if (gemsReward > 0) {
        setLearningGems((currentGems) => currentGems + gemsReward);
      }

      const updated = [...prev, key];

      // Mark lesson as completed if core activities (architecture or practice) are completed
      if (activityType === "architecture" || activityType === "practice") {
        setCompletedLessons((prevLessons) =>
          prevLessons.includes(lessonId) ? prevLessons : [...prevLessons, lessonId]
        );
      }

      // Sync to backend API
      apiFetch("/api/student/activities/complete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          lessonId,
          activityType,
          grade: currentGrade,
          xpReward,
          gemsReward,
        }),
      })
        .then(async (res) => {
          // The server decides the reward (the notification shows its amount),
          // so the header takes the server's totals, not the guess added above.
          const json = await res.json().catch(() => null);
          if (json?.success && typeof json.data?.xpTotal === "number") {
            setXpPoints(json.data.xpTotal);
            if (typeof json.data.gemsTotal === "number") setLearningGems(json.data.gemsTotal);
          } else {
            void refreshProfile();
          }
        })
        .catch((err) => console.error("Failed to post completed activity", err));

      return updated;
    });
  };

  const isActivityCompleted = (lessonId: string, activityType: string) => {
    return completedActivities.includes(`${lessonId}_${activityType}`);
  };

  const unlockBadge = (badgeId: string) => {
    setUnlockedBadges((prev) => {
      if (!prev.includes(badgeId)) {
        return [...prev, badgeId];
      }
      return prev;
    });
  };

  // Compute active lesson data
  const allTopics = curriculum ? curriculum.chapters.flatMap(c => c.topics) : [];
  const activeLessonData = allTopics.find(t => t.id === activeLessonId) || (allTopics.length > 0 ? allTopics[0] : null);

  const goToNextLesson = () => {
    if (!activeLessonId || allTopics.length === 0) return;
    const currentIndex = allTopics.findIndex(t => t.id === activeLessonId);
    if (currentIndex >= 0 && currentIndex < allTopics.length - 1) {
      setActiveLessonId(allTopics[currentIndex + 1].id);
    }
  };

  const goToPrevLesson = () => {
    if (!activeLessonId || allTopics.length === 0) return;
    const currentIndex = allTopics.findIndex(t => t.id === activeLessonId);
    if (currentIndex > 0) {
      setActiveLessonId(allTopics[currentIndex - 1].id);
    }
  };

  return (
    <StudentContext.Provider
      value={{
        studentName,
        studentEmail,
        currentGrade,
        gradeReady,
        applyProfile,
        fullAccess,
        switchGrade,
        refreshProfile,
        curriculum,
        activeLessonId,
        activeLessonData,
        setActiveLessonId,
        goToNextLesson,
        goToPrevLesson,
        xpPoints,
        addXp,
        learningGems,
        addGems,
        streakDays,
        completedLessons,
        completeLesson,
        completedActivities,
        completeActivity,
        isActivityCompleted,
        unlockedBadges,
        unlockBadge,
      }}
    >
      {children}
    </StudentContext.Provider>
  );
};

export const useStudentContext = () => {
  const context = useContext(StudentContext);
  if (context === undefined) {
    throw new Error("useStudentContext must be used within a StudentProvider");
  }
  return context;
};

export const useStudent = useStudentContext;
