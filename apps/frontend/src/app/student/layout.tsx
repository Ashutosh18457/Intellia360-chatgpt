"use client";

import React, { Suspense } from "react";
import Header from "@/components/common/Header";
import Sidebar from "@/components/student/Sidebar";
import StickyBottomContainer from "@/components/student/StickyBottomContainer";
import SessionGuard from "@/components/auth/SessionGuard";
import MembershipGate from "@/components/billing/MembershipGate";
import GradeSwitchOffer from "@/components/student/GradeSwitchOffer";
import { StudentProvider } from "@/context/StudentContext";
import "@/styles/layout.css";
import "@/styles/student-sidebar.css";

export default function StudentLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <StudentProvider>
      <SessionGuard area="student">
        <div className="student-shell">
          <Header />
          <div className="student-body">
            <Sidebar />
            <main className="student-main-content">
              <Suspense fallback={null}>
                <GradeSwitchOffer />
              </Suspense>
              <MembershipGate>{children}</MembershipGate>
            </main>
          </div>
          <Suspense fallback={null}>
            <StickyBottomContainer />
          </Suspense>
        </div>
      </SessionGuard>
    </StudentProvider>
  );
}
