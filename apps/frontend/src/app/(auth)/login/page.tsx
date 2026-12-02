"use client";

import React, {
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { useAuth } from "@/context/AuthContext";
import { postLoginPath } from "@intellia360/shared/auth/roles";
import { isStudentGrade } from "@intellia360/shared/content/grades";
import { OPEN_GRADE_PARAM } from "@/components/student/GradeSwitchOffer";
import GoogleSignIn, { googleSignInConfigured } from "@/components/auth/GoogleSignIn";

import "./login.css";

/* =========================================================
   DAILY WISDOM & MOTIVATION QUOTES (EASTER EGG)
   ========================================================= */

const DAILY_WISDOM: string[] = [
  "Tip: A bug you fix today is a feature tomorrow! 🧠",
  "Fun fact: The first computer bug was an actual moth! 🦋",
  "You're only 1 lesson away from Level 4 Mastery! ⚡",
  "Secret: 20 minutes of daily practice beats 5 hours on Sunday! 💡",
  "Pro tip: Read errors from bottom to top — save hours of debugging! 🔍",
  "Power-up: Curiosity is the greatest superpower in tech! 🚀",
  "Consistency is key: Code something small every single day! 🌟",
];

/* =========================================================
   ICONS
   ========================================================= */

function MailIcon() {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="2" y="4" width="20" height="16" rx="2" />
      <path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7" />
    </svg>
  );
}

function LockIcon() {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <rect x="3" y="11" width="18" height="11" rx="2" />
      <path d="M7 11V7a5 5 0 0 1 10 0v4" />
    </svg>
  );
}

function EyeIcon({ open }: { open: boolean }) {
  return open ? (
    <svg
      width="18"
      height="18"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7z" />
      <circle cx="12" cy="12" r="3" />
    </svg>
  ) : (
    <svg
      width="18"
      height="18"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94" />
      <path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19" />
      <line x1="1" y1="1" x2="23" y2="23" />
    </svg>
  );
}

function ArrowIcon() {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M5 12h14" />
      <path d="m12 5 7 7-7 7" />
    </svg>
  );
}

/* =========================================================
   NEXT PARAM HELPER
   ========================================================= */

function readNextParam(): string | null {
  if (typeof window === "undefined") return null;
  const params = new URLSearchParams(window.location.search);
  const next = params.get("next");
  if (next) return next;
  // A grade card on /courses (?grade=grade3): open the courses, offering that grade.
  const grade = params.get("grade");
  return isStudentGrade(grade) ? `/student/courses?${OPEN_GRADE_PARAM}=${grade}` : null;
}

/** Create Account keeps the grade the visitor chose on /courses. */
function registerHref(): string {
  if (typeof window === "undefined") return "/register";
  const grade = new URLSearchParams(window.location.search).get("grade");
  return isStudentGrade(grade) ? `/register?grade=${grade}` : "/register";
}

/* =========================================================
   LOGIN PAGE COMPONENT
   ========================================================= */

export default function LoginPage() {
  const { login, status, user } = useAuth();
  const router = useRouter();

  const [emailOrUsername, setEmailOrUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [rememberMe, setRememberMe] = useState(false);

  const [loading, setLoading] = useState(false);

  const [error, setError] = useState("");
  const [unverified, setUnverified] = useState(false);

  const [activeField, setActiveField] = useState<"email" | "password" | null>(
    null
  );

  // 3D Mascot Cursor Tracking Coordinates
  const [tilt, setTilt] = useState({ rotateX: 0, rotateY: 0 });

  // Easter Egg States: Joyful Jump, Custom Wisdom & Floating Score
  const [mascotJump, setMascotJump] = useState(false);
  const [easterEggMessage, setEasterEggMessage] = useState<string | null>(null);
  const [floatingScoreId, setFloatingScoreId] = useState<number | null>(null);

  const signingInHere = useRef(false);
  const easterEggTimerRef = useRef<NodeJS.Timeout | null>(null);

  /* =========================================================
     MASCOT CURSOR TRACKING
     ========================================================= */

  useEffect(() => {
    function handleMouseMove(e: MouseEvent) {
      if (window.innerWidth < 960) return;

      const { innerWidth, innerHeight } = window;
      const offsetX = (e.clientX / innerWidth - 0.5) * 12;
      const offsetY = (e.clientY / innerHeight - 0.5) * -12;

      setTilt({
        rotateX: Math.max(-8, Math.min(8, offsetY)),
        rotateY: Math.max(-10, Math.min(10, offsetX)),
      });
    }

    window.addEventListener("mousemove", handleMouseMove);
    return () => window.removeEventListener("mousemove", handleMouseMove);
  }, []);

  /* =========================================================
     AUTH REDIRECT
     ========================================================= */

  useEffect(() => {
    if (status !== "authenticated" || !user || signingInHere.current) {
      return;
    }

    router.replace(postLoginPath(user.role, readNextParam()));
  }, [status, user, router]);

  /* =========================================================
     GOOGLE LOGIN
     ========================================================= */

  const onGoogleStart = useCallback(() => {
    signingInHere.current = true;
    setError("");
  }, []);

  const onGoogleError = useCallback((message: string) => {
    signingInHere.current = false;
    setError(message);
  }, []);

  /* =========================================================
     LOGIN SUBMISSION
     ========================================================= */

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();

    setError("");
    setUnverified(false);
    setLoading(true);
    setActiveField(null);

    signingInHere.current = true;

    try {
      const result = await login(
        {
          emailOrUsername,
          password,
          rememberMe,
        },
        {
          next: readNextParam(),
        }
      );

      if (!result.success) {
        signingInHere.current = false;

        if (result.unverified) {
          setUnverified(true);
        }

        setError(result.message);
      }
    } catch {
      signingInHere.current = false;
      setError("Something went wrong. Please try again.");
    } finally {
      setLoading(false);
    }
  }

  /* =========================================================
     EASTER EGG HANDLER: CLICK FOR WISDOM & HIGH-JUMP
     ========================================================= */

  const handleMascotEasterEgg = () => {
    // Trigger joyful high jump & spin
    setMascotJump(true);
    setTimeout(() => setMascotJump(false), 850);

    // Pick a random wisdom quote that is different from current
    const availableQuotes = DAILY_WISDOM.filter((q) => q !== easterEggMessage);
    const randomQuote =
      availableQuotes[Math.floor(Math.random() * availableQuotes.length)];
    setEasterEggMessage(randomQuote);

    // Spawn floating score point
    const newId = Date.now();
    setFloatingScoreId(newId);
    setTimeout(() => setFloatingScoreId(null), 1400);

    // Reset speech bubble after 5.5 seconds back to normal state
    if (easterEggTimerRef.current) clearTimeout(easterEggTimerRef.current);
    easterEggTimerRef.current = setTimeout(() => {
      setEasterEggMessage(null);
    }, 5500);
  };

  /* =========================================================
     MASCOT ACTIVITY STATE & SPEECH
     ========================================================= */

  const getMascotActivity = () => {
    if (loading) {
      return {
        activityClass: "activity-launching",
        speech: "Powering up your learning space! 🚀",
        icon: "✨",
      };
    }
    if (error) {
      return {
        activityClass: "activity-error-shake",
        speech: "Oops! Let's double-check those details 🤔",
        icon: "💡",
      };
    }
    if (easterEggMessage) {
      return {
        activityClass: "activity-wisdom",
        speech: easterEggMessage,
        icon: "💎",
      };
    }
    if (activeField === "password") {
      if (showPassword) {
        return {
          activityClass: "activity-peeking",
          speech: "Checking password visibility! 👀",
          icon: "🔍",
        };
      }
      return {
        activityClass: "activity-hiding-password",
        speech: "No peeking! Your credentials are safe 🙈",
        icon: "🔒",
      };
    }
    if (activeField === "email") {
      return {
        activityClass: "activity-focus-email",
        speech: "Looking up your learning records... 📝",
        icon: "🎯",
      };
    }
    return {
      activityClass: "activity-idle",
      speech: "Welcome back! Ready to learn today? 👋",
      icon: "🌟",
    };
  };

  const mascotActivity = getMascotActivity();

  return (
    <div className="auth-shell">
      <main className="auth-showcase-container">
        {/* =================================================
            LEFT: WHITE SHOWCASE WITH INTERACTIVE MASCOT
            ================================================= */}
        <section className="showcase-visual-col" aria-label="Course Showcase">
          {/* Top Live Milestone Pill */}
          <div className="showcase-live-pill">
            <span className="live-pulse-dot" />
            <span>3,800+ Students Learning Right Now</span>
          </div>

          {/* Central 3D Mascot Stage */}
          <div className="showcase-stage">


            {/* MASCOT ARTWORK WITH CLICKABLE EASTER EGG */}
            <div
              className={`showcase-artwork-wrap ${mascotActivity.activityClass} ${mascotJump ? "mascot-joyful-jump" : ""
                }`}
              style={{
                transform: `perspective(900px) rotateX(${tilt.rotateX}deg) rotateY(${tilt.rotateY}deg)`,
              }}
              onClick={handleMascotEasterEgg}
              title="Click me for Daily Wisdom!"
            >
              {/* Dynamic Interactive Speech Bubble */}
              <div className="mascot-speech-bubble" key={mascotActivity.speech}>
                <span className="speech-icon">{mascotActivity.icon}</span>
                <span className="speech-text">{mascotActivity.speech}</span>
                <div className="speech-arrow" />
              </div>

              {/* Floating +10 Motivation Reward Point */}
              {floatingScoreId && (
                <div className="floating-motivation-badge" key={floatingScoreId}>
                  +10 Motivation ✨
                </div>
              )}

              {/* Click Me For Daily Wisdom Badge */}
              <button
                type="button"
                className="mascot-easter-egg-badge"
                onClick={(e) => {
                  e.stopPropagation();
                  handleMascotEasterEgg();
                }}
              >
                <span>✨ Click me for Daily Wisdom</span>
              </button>

              {/* Standalone Mascot Image */}
              <img
                src="/assets/images/intellia360-mascot.png"
                alt="Intellia360 Learning Mascot"
                className="showcase-mascot-img"
                loading="eager"
              />

              {/* Ground Shadow */}
              <div className="showcase-artwork-shadow" />
            </div>


          </div>

          {/* Showcase Quote Footer */}
          <div className="showcase-footer-quote">
            <p className="quote-text">
              &ldquo;Transforming curiosity into technical excellence every day.&rdquo;
            </p>
            <span className="quote-author">— Intellia360 Academic Council</span>
          </div>
        </section>

        {/* =================================================
            RIGHT: PROFESSIONAL LOGIN CARD
            ================================================= */}
        <section className="auth-card-col">
          <div className="auth-card">


            {/* HEADINGS */}
            <div className="auth-header">
              <h1 className="auth-card-title">Welcome Back!</h1>
              <p className="auth-card-subtitle">
                Sign in to continue your learning journey.
              </p>
            </div>

            {/* FORM */}
            <form className="auth-form" onSubmit={handleSubmit} noValidate>
              {/* ERROR BANNER */}
              {error && !unverified && (
                <div className="auth-error-banner" role="alert">
                  <span className="error-symbol">!</span>
                  <span>{error}</span>
                </div>
              )}

              {/* UNVERIFIED EMAIL ALERT */}
              {unverified && (
                <div className="auth-unverified" role="alert">
                  <div className="auth-unverified-icon">!</div>
                  <div className="auth-unverified-content">
                    <strong>Email not verified</strong>
                    <p>
                      Please check your inbox and verify your email before logging in.
                    </p>
                    <Link
                      href={`/resend-verification?email=${encodeURIComponent(
                        emailOrUsername
                      )}`}
                    >
                      Resend verification email &rarr;
                    </Link>
                  </div>
                </div>
              )}

              {/* EMAIL FIELD */}
              <div className="auth-field">
                <label className="auth-field-label" htmlFor="login-email">
                  Email
                </label>
                <div
                  className={`auth-input-wrap ${activeField === "email" ? "is-active" : ""
                    }`}
                >
                  <span className="auth-input-icon">
                    <MailIcon />
                  </span>
                  <input
                    id="login-email"
                    type="text"
                    className="auth-input"
                    placeholder="Enter your email"
                    value={emailOrUsername}
                    onFocus={() => setActiveField("email")}
                    onBlur={() => setActiveField(null)}
                    onChange={(e) => setEmailOrUsername(e.target.value)}
                    autoComplete="username"
                    required
                  />
                </div>
              </div>

              {/* PASSWORD FIELD */}
              <div className="auth-field">
                <label className="auth-field-label" htmlFor="login-password">
                  Password
                </label>
                <div
                  className={`auth-input-wrap ${activeField === "password" ? "is-active" : ""
                    }`}
                >
                  <span className="auth-input-icon">
                    <LockIcon />
                  </span>
                  <input
                    id="login-password"
                    type={showPassword ? "text" : "password"}
                    className="auth-input has-right-btn"
                    placeholder="Enter your password"
                    value={password}
                    onFocus={() => setActiveField("password")}
                    onBlur={() => setActiveField(null)}
                    onChange={(e) => setPassword(e.target.value)}
                    autoComplete="current-password"
                    required
                  />
                  <button
                    type="button"
                    className="auth-password-toggle"
                    onClick={() => setShowPassword((v) => !v)}
                    aria-label={showPassword ? "Hide password" : "Show password"}
                  >
                    <EyeIcon open={showPassword} />
                  </button>
                </div>
              </div>

              {/* REMEMBER ME & FORGOT PASSWORD */}
              <div className="auth-options-row">
                <label className="auth-checkbox-wrap">
                  <input
                    type="checkbox"
                    id="login-remember"
                    checked={rememberMe}
                    onChange={(e) => setRememberMe(e.target.checked)}
                  />
                  <span className="custom-checkbox" />
                  <span>Remember me</span>
                </label>

                <Link href="/forgot-password" className="auth-forgot-link">
                  Forgot password?
                </Link>
              </div>

              {/* PRIMARY SIGN IN BUTTON */}
              <button
                type="submit"
                id="login-submit"
                className="auth-submit-btn"
                disabled={loading}
              >
                <span>{loading ? "Signing in..." : "Sign In"}</span>
                {!loading && <ArrowIcon />}
                {loading && <span className="login-loader" />}
              </button>

              {/* Google is the only other way in; hidden until it is configured. */}
              {googleSignInConfigured && (
                <>
                  <div className="auth-divider">
                    <span>OR CONTINUE WITH</span>
                  </div>
                  <div className="auth-social-row">
                    <GoogleSignIn next={readNextParam()} onStart={onGoogleStart} onError={onGoogleError} />
                  </div>
                </>
              )}

              {/* FOOTER SWITCH */}
              <p className="auth-footer-switch">
                Don&apos;t have an account?{" "}
                <Link
                  href="/register"
                  className="auth-create-link"
                  onClick={(event) => {
                    const href = registerHref();
                    if (href === "/register") return;
                    event.preventDefault();
                    router.push(href);
                  }}
                >
                  Create Account
                </Link>
              </p>
            </form>
          </div>

          {/* SECURITY BADGE */}
          <div className="auth-bottom-note">
            <span className="secure-pulse-dot" />
            <span>Secure learning environment</span>
          </div>
        </section>
      </main>
    </div>
  );
}