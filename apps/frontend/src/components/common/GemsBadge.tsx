"use client";
import React from "react";

interface GemsBadgeProps {
  learningGems?: number;
}

export default function GemsBadge({ learningGems = 0 }: GemsBadgeProps) {
  return (
    <div className="stat-badge gems-badge" title={`${learningGems} Learning Gems`}>
      <span className="badge-icon">💎</span>
      <div className="badge-content">
        <span className="badge-value">{learningGems}</span>
        <span className="badge-label">Gems</span>
      </div>
    </div>
  );
}
