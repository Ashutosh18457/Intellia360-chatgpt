"use client";
import React from "react";

interface StreakBadgeProps {
  streakDays?: number;
}

export default function StreakBadge({ streakDays = 1 }: StreakBadgeProps) {
  return (
    <div className="stat-badge streak-badge" title={`${streakDays}-day learning streak`}>
      <span className="badge-icon">🔥</span>
      <div className="badge-content">
        <span className="badge-value">{streakDays}</span>
        <span className="badge-label">Day Streak</span>
      </div>
    </div>
  );
}
