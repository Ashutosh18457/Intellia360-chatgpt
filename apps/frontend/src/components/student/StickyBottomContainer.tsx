"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Maximize2, Minimize2, RotateCcw } from "lucide-react";
import { useStudentContext } from "@/context/StudentContext";
import type { AiTutorApplicationStatus, AiTutorCitation } from "@intellia360/shared/types/api/aiTutor";
import { apiFetch } from "@/lib/api";
import "./StickyBottomContainer.css";

interface ChatMessage {
  sender: "bot" | "user";
  text: string;
  /** Curriculum citations retained internally without rendering visible labels. */
  citations?: AiTutorCitation[];
  status?: AiTutorApplicationStatus;
  /** The daily question limit was reached: offer the membership page. */
  upgrade?: boolean;
}

interface AITutorResponse {
  success?: boolean;
  answer?: string;
  accessAllowed?: boolean;
  requiresPurchase?: boolean;
  grade?: string;
  lessonId?: string;
  topic?: string;
  status?: AiTutorApplicationStatus;
  citations?: AiTutorCitation[];
}

function createConversationId(): string {
  return `conv_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
}

export default function StickyBottomContainer() {
  const { activeLessonData, currentGrade, gradeReady, xpPoints, learningGems } = useStudentContext();
  const searchParams = useSearchParams();

  const [isOpen, setIsOpen] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [inputQuery, setInputQuery] = useState("");
  const [isTyping, setIsTyping] = useState(false);
  const [isResetting, setIsResetting] = useState(false);
  const [conversationId, setConversationId] = useState<string>(() => createConversationId());

  const lessonTitle =
    activeLessonData?.title || "Your Current Lesson";

  const lessonId =
    activeLessonData?.id ||
    searchParams.get("lessonId") ||
    "";

  // The server resolves the lesson's topic and the learner profile itself.
  const topic = "";

  // Curriculum topics carry no grade of their own; the student's grade lives on
  // the context. Reading it from the topic always sent "grade1", so every
  // student above grade 1 was told their grade was locked. Until the profile has
  // loaded the grade is only a default, so none is sent and the server uses the
  // student's stored grade.
  const grade = gradeReady ? currentGrade : undefined;

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [lockedWelcomeText, setLockedWelcomeText] = useState<string | null>(null);

  const popupRef = useRef<HTMLDivElement>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const conversationEpochRef = useRef(0);
  const previousGradeRef = useRef<string | null>(null);

  const greetingText =
    lockedWelcomeText ??
    `Hey there! 👋 I'm your Intellia AI Tutor. Ask me anything about ${lessonTitle}! 🚀`;
  const displayedMessages: ChatMessage[] = [
    { sender: "bot", text: greetingText },
    ...messages,
  ];

  /* -------------------------------
     Clear local conversation when verified grade switches
  -------------------------------- */
  useEffect(() => {
    if (!gradeReady) return;
    if (previousGradeRef.current !== null && previousGradeRef.current !== currentGrade) {
      conversationEpochRef.current += 1;
      setConversationId(createConversationId());
      setMessages([]);
      setLockedWelcomeText(null);
      setIsTyping(false);
    }
    previousGradeRef.current = currentGrade;
  }, [currentGrade, gradeReady]);

  /* -------------------------------
     Auto scroll
  -------------------------------- */
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({
      behavior: "smooth",
      block: "nearest",
    });
  }, [messages, isTyping, isFullscreen, isOpen]);

  /* -------------------------------
     Focus input on open / mode toggle
  -------------------------------- */
  useEffect(() => {
    if (!isOpen) return;
    const timer = window.setTimeout(() => {
      inputRef.current?.focus({ preventScroll: true });
    }, 30);
    return () => window.clearTimeout(timer);
  }, [isOpen, isFullscreen]);

  /* -------------------------------
     Outside click (compact mode only)
  -------------------------------- */
  useEffect(() => {
    if (!isOpen || isFullscreen) return;

    const handleClickOutside = (event: MouseEvent) => {
      if (!popupRef.current) return;

      const target = event.target as Node;
      const floatingButton = document.getElementById(
        "ai-tutor-floating-btn"
      );

      if (
        !popupRef.current.contains(target) &&
        !floatingButton?.contains(target)
      ) {
        setIsOpen(false);
      }
    };

    document.addEventListener("mousedown", handleClickOutside);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
    };
  }, [isOpen, isFullscreen]);

  /* -------------------------------
     Escape key exits full-screen or closes compact
  -------------------------------- */
  useEffect(() => {
    if (!isOpen) return;

    const handleEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (isFullscreen) {
        setIsFullscreen(false);
      } else {
        setIsOpen(false);
      }
    };

    window.addEventListener("keydown", handleEscape);
    return () => window.removeEventListener("keydown", handleEscape);
  }, [isOpen, isFullscreen]);

  /* -------------------------------
     NEW CONVERSATION / SERVER RESET
  -------------------------------- */
  const handleResetConversation = async () => {
    if (isTyping || isResetting) return;
    const prevConversationId = conversationId;
    conversationEpochRef.current += 1;
    setIsResetting(true);
    setConversationId(createConversationId());
    setMessages([]);
    setLockedWelcomeText(null);

    try {
      await apiFetch("/api/student/ai-tutor/reset", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ conversationId: prevConversationId }),
      });
    } catch (error) {
      console.error("AI Tutor reset error:", error);
    } finally {
      setIsResetting(false);
      inputRef.current?.focus({ preventScroll: true });
    }
  };

  /* -------------------------------
     REAL AI SEND
  -------------------------------- */
  const handleSend = async (textToSend?: string) => {
    const text = (textToSend ?? inputQuery).trim();

    if (!text || isTyping || isResetting) return;

    const requestEpoch = conversationEpochRef.current;
    const activeConvId = conversationId;

    const userMessage: ChatMessage = {
      sender: "user",
      text,
    };

    if (lockedWelcomeText === null) {
      setLockedWelcomeText(greetingText);
    }
    setMessages((prev) => [...prev, userMessage]);
    setInputQuery("");
    setIsTyping(true);

    try {
      const response = await apiFetch("/api/student/ai-tutor", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          message: text,
          grade,
          conversationId: activeConvId,
          lessonId,
          lessonTitle,
          topic,
        }),
      });

      const data: AITutorResponse = await response.json();

      // Ignore stale responses if the student reset or switched grades mid-flight.
      if (conversationEpochRef.current !== requestEpoch) {
        return;
      }

      if (!response.ok || !data.answer) {
        throw new Error("AI Tutor response unavailable");
      }

      setMessages((prev) => [
        ...prev,
        {
          sender: "bot",
          text: data.answer as string,
          citations: data.citations ?? [],
          status: data.status,
          upgrade: data.requiresPurchase === true && data.accessAllowed === false,
        },
      ]);
    } catch (error) {
      if (conversationEpochRef.current !== requestEpoch) {
        return;
      }
      console.error("AI Tutor error:", error);

      setMessages((prev) => [
        ...prev,
        {
          sender: "bot",
          text:
            "Oops! 🤖 I couldn't connect right now. Please try again in a moment. 💫",
        },
      ]);
    } finally {
      if (conversationEpochRef.current === requestEpoch) {
        setIsTyping(false);
      }
    }
  };

  const handleKeyDown = (
    event: React.KeyboardEvent<HTMLInputElement>
  ) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      handleSend();
    }
  };

  return (
    <div className="ai-tutor-floating-container">

      {/* =====================================================
          CHAT WINDOW
      ====================================================== */}
      {isOpen && (
        <div
          ref={popupRef}
          className={`ai-tutor-popup gamified-ai-popup${
            isFullscreen ? " ai-tutor-fullscreen" : ""
          }`}
          role="dialog"
          aria-modal={isFullscreen}
          aria-label="Intellia AI Tutor"
        >

          {/* =================================================
              HEADER
          ================================================== */}
          <header className="ai-gamified-header">

            <div className="ai-header-background-glow" />

            <div className="ai-header-main">

              {/* Robot */}
              <div className="ai-header-robot">
                <RobotMascotSvg />
                <span className="ai-online-dot" />
                <span className="robot-sparkle sparkle-1">✦</span>
                <span className="robot-sparkle sparkle-2">✦</span>
              </div>

              {/* Title */}
              <div className="ai-header-title">
                <h2>
                  Intellia AI Tutor
                  <span>✨</span>
                </h2>

                <p>
                  Your learning buddy 🚀
                  <span className="ai-live">
                    ● Online
                  </span>
                </p>
              </div>

              {/* Header actions: New conversation + Expand/Restore + Close */}
              <div className="ai-header-actions">
                <button
                  type="button"
                  className="ai-reset-button"
                  onClick={() => void handleResetConversation()}
                  disabled={isTyping || isResetting}
                  title="New conversation"
                  aria-label="New conversation"
                >
                  <RotateCcw size={15} aria-hidden="true" />
                </button>

                <button
                  type="button"
                  className="ai-fullscreen-button"
                  onClick={() => setIsFullscreen((prev) => !prev)}
                  title={isFullscreen ? "Restore compact window" : "Expand to full screen"}
                  aria-label={isFullscreen ? "Restore compact window" : "Expand to full screen"}
                >
                  {isFullscreen ? (
                    <Minimize2 size={17} aria-hidden="true" />
                  ) : (
                    <Maximize2 size={17} aria-hidden="true" />
                  )}
                </button>

                <button
                  type="button"
                  className="ai-close-button"
                  onClick={() => setIsOpen(false)}
                  title="Close AI Tutor"
                  aria-label="Close AI Tutor"
                >
                  ×
                </button>
              </div>
            </div>

            {/* Stats */}
            <div className="ai-stats-row">

              <div className="ai-stat level-stat">
                <span>🏆</span>
                <div>
                  <small>Level</small>
                  <strong>2</strong>
                </div>
              </div>

              <div className="ai-stat">
                <span>⭐</span>
                <div>
                  <small>XP</small>
                  <strong>{xpPoints}</strong>
                </div>
              </div>

              <div className="ai-stat">
                <span>💎</span>
                <div>
                  <small>Gems</small>
                  <strong>{learningGems}</strong>
                </div>
              </div>

            </div>
          </header>


          {/* =================================================
              CHAT BODY
          ================================================== */}
          <main className="ai-chat-body">

            {/* Decorative stars */}
            <div className="chat-star star-a">✦</div>
            <div className="chat-star star-b">✧</div>
            <div className="chat-star star-c">✦</div>
            <div className="chat-star star-d">✧</div>

            <div className="ai-messages">

              {displayedMessages.map((msg, idx) => (
                <div
                  key={`${msg.sender}-${idx}`}
                  className={`ai-message-row ${msg.sender}`}
                >

                  {/* AI avatar */}
                  {msg.sender === "bot" && (
                    <div className="ai-message-avatar">
                      <RobotMascotSvg />
                    </div>
                  )}

                  <div className="ai-message-wrapper">

                    <div className="ai-message-name">
                      {msg.sender === "bot"
                        ? "Intellia AI"
                        : "You"}
                    </div>

                    <div
                      className={`ai-message-bubble ${msg.sender === "bot"
                          ? "ai-bubble"
                          : "user-bubble"
                        }`}
                    >
                      {msg.text}
                      {msg.upgrade && (
                        <>
                          {" "}
                          <Link href="/student/membership" style={{ fontWeight: 700, textDecoration: "underline" }}>
                            See membership plans →
                          </Link>
                        </>
                      )}
                    </div>

                  </div>

                  {/* User avatar */}
                  {msg.sender === "user" && (
                    <div className="user-message-avatar">
                      👦
                    </div>
                  )}

                </div>
              ))}


              {/* =================================================
                  TYPING
              ================================================== */}
              {isTyping && (
                <div className="ai-message-row bot">

                  <div className="ai-message-avatar">
                    <RobotMascotSvg />
                  </div>

                  <div className="ai-message-wrapper">

                    <div className="ai-message-name">
                      Intellia AI is thinking...
                    </div>

                    <div className="ai-message-bubble ai-bubble typing-bubble">

                      <span />
                      <span />
                      <span />

                    </div>

                  </div>

                </div>
              )}

              <div ref={messagesEndRef} />

            </div>
          </main>


          {/* =================================================
              INPUT
          ================================================== */}
          <footer className="ai-chat-footer">

            <div className="ai-input-container">

              <span className="input-sparkle">
                ✨
              </span>

              <input
                ref={inputRef}
                type="text"
                value={inputQuery}
                onChange={(e) =>
                  setInputQuery(e.target.value)
                }
                onKeyDown={handleKeyDown}
                disabled={isTyping}
                placeholder={
                  isTyping
                    ? "Intellia is thinking..."
                    : "Ask your question..."
                }
              />

              <button
                type="button"
                className="ai-send-button"
                onClick={() => handleSend()}
                disabled={
                  !inputQuery.trim() || isTyping
                }
                aria-label="Send"
              >
                {isTyping ? "⏳" : "➤"}
              </button>

            </div>

            <div className="ai-footer-text">
              <span>🧠 Learn</span>
              <i>•</i>
              <span>💡 Ask</span>
              <i>•</i>
              <span>🚀 Grow</span>
            </div>

          </footer>

        </div>
      )}


      {/* =====================================================
          FLOATING BUTTON
      ====================================================== */}
      {(!isOpen || !isFullscreen) && (
        <button
          id="ai-tutor-floating-btn"
          type="button"
          className="ai-tutor-toggle-btn gamified-ai-toggle"
          onClick={() => setIsOpen((prev) => !prev)}
          title="Open Intellia AI Tutor"
          aria-label="Open Intellia AI Tutor"
        >

          <span className="toggle-robot">
            🤖
          </span>

          <span className="toggle-glow" />

          <span className="notification-badge">
            1
          </span>

          <span className="ai-tutor-toggle-label">
            Chat with Intellia AI Tutor
          </span>

        </button>
      )}

    </div>
  );
}



/* =========================================================
   ROBOT MASCOT
========================================================= */

function RobotMascotSvg() {
  return (
    <svg
      viewBox="0 0 36 36"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      width="42"
      height="42"
    >

      {/* Antenna */}
      <line
        x1="18"
        y1="4"
        x2="18"
        y2="8"
        stroke="#ffffff"
        strokeWidth="2"
        strokeLinecap="round"
      />

      <circle
        cx="18"
        cy="3"
        r="2"
        fill="#facc15"
      />

      {/* Head */}
      <rect
        x="6"
        y="8"
        width="24"
        height="18"
        rx="6"
        fill="#ffffff"
      />

      {/* Screen */}
      <rect
        x="9"
        y="11"
        width="18"
        height="10"
        rx="3"
        fill="#121b4d"
      />

      {/* Eyes */}
      <circle
        cx="14"
        cy="16"
        r="2"
        fill="#38bdf8"
      />

      <circle
        cx="22"
        cy="16"
        r="2"
        fill="#38bdf8"
      />

      {/* Eye highlights */}
      <circle
        cx="14.5"
        cy="15.5"
        r="0.7"
        fill="#ffffff"
      />

      <circle
        cx="22.5"
        cy="15.5"
        r="0.7"
        fill="#ffffff"
      />

      {/* Smile */}
      <path
        d="M15 19 Q18 21 21 19"
        stroke="#38bdf8"
        strokeWidth="1"
        fill="none"
        strokeLinecap="round"
      />

      {/* Cheeks */}
      <rect
        x="7"
        y="15"
        width="1.5"
        height="4"
        rx="0.7"
        fill="#818cf8"
      />

      <rect
        x="27.5"
        y="15"
        width="1.5"
        height="4"
        rx="0.7"
        fill="#818cf8"
      />

      {/* Body */}
      <path
        d="M11 26 L25 26 L27 32 L9 32 Z"
        fill="#ffffff"
        fillOpacity="0.9"
      />

    </svg>
  );
}
