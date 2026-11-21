"use client";
import React from "react";

interface XPBadgeProps {
  xpPoints?: number;
}

export default function XPBadge({ xpPoints = 0 }: XPBadgeProps) {
  return (
    <div className="stat-badge xp-badge" title={`${xpPoints} XP Points`}>
      <span className="badge-icon">⭐</span>
      <div className="badge-content">
        <span className="badge-value">{xpPoints}</span>
        <span className="badge-label">XP Points</span>
      </div>
    </div>
  );
}
