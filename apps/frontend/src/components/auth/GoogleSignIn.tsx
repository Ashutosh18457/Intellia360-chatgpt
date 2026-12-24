"use client";

/**
 * "Sign in with Google" for the login and register pages (Google Identity
 * Services). Google returns an ID token, POST /api/auth/google verifies it and
 * signs the user in, creating a student account the first time.
 *
 * The button only appears when NEXT_PUBLIC_GOOGLE_CLIENT_ID holds a real OAuth
 * client id. A placeholder (the live site was built with "-") makes Google
 * answer "Error 401: invalid_client", so it is treated as not configured.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch } from "@/lib/api";
import { useAuth } from "@/context/AuthContext";
import type { AuthUser } from "@intellia360/shared/types/auth";

declare global {
  interface Window {
    google?: {
      accounts: {
        id: {
          initialize(config: { client_id: string; callback: (r: { credential: string }) => void }): void;
          renderButton(el: HTMLElement, opts: object): void;
          prompt(): void;
        };
      };
    };
  }
}

const CLIENT_ID = process.env.NEXT_PUBLIC_GOOGLE_CLIENT_ID?.trim() ?? "";
const SCRIPT_ID = "google-gsi";

/** Whether Google sign-in can work on this build. */
export const googleSignInConfigured = /\.apps\.googleusercontent\.com$/.test(CLIENT_ID);

function loadScript(): Promise<void> {
  return new Promise((resolve, reject) => {
    if (window.google) return resolve();
    const existing = document.getElementById(SCRIPT_ID) as HTMLScriptElement | null;
    const script = existing ?? document.createElement("script");
    script.addEventListener("load", () => resolve());
    script.addEventListener("error", () => reject(new Error("Google sign-in could not be loaded.")));
    if (!existing) {
      script.id = SCRIPT_ID;
      script.src = "https://accounts.google.com/gsi/client";
      script.async = true;
      document.body.appendChild(script);
    }
  });
}

export default function GoogleSignIn({
  text = "signin_with",
  next = null,
  onStart,
  onError,
}: {
  text?: "signin_with" | "signup_with" | "continue_with";
  /** Where to go after signing in (the login page's ?next=). */
  next?: string | null;
  /** Google handed back an account and we're signing in with it. */
  onStart?: () => void;
  onError: (message: string) => void;
}) {
  const { completeLogin } = useAuth();
  const slot = useRef<HTMLDivElement>(null);
  const [busy, setBusy] = useState(false);

  const handleCredential = useCallback(
    async ({ credential }: { credential: string }) => {
      setBusy(true);
      onStart?.();
      try {
        // The API is a separate origin and must set the session cookie.
        const res = await apiFetch("/api/auth/google", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ credential }),
        });
        const json = await res.json();
        if (json.success && json.data) completeLogin(json.data as AuthUser, next);
        else onError(json.message ?? "Google sign-in failed.");
      } catch {
        onError("Google sign-in failed. Please try again.");
      } finally {
        setBusy(false);
      }
    },
    [completeLogin, next, onStart, onError]
  );

  useEffect(() => {
    if (!googleSignInConfigured) return;
    let cancelled = false;
    loadScript()
      .then(() => {
        if (cancelled || !window.google || !slot.current) return;
        window.google.accounts.id.initialize({ client_id: CLIENT_ID, callback: handleCredential });
        // Google draws a fixed-width button: match the form so it never spills
        // over its neighbours (Google allows 200–400 px).
        const width = Math.round(Math.min(400, Math.max(200, slot.current.clientWidth)));
        window.google.accounts.id.renderButton(slot.current, { theme: "outline", size: "large", text, width });
      })
      .catch((err: Error) => onError(err.message));
    return () => {
      cancelled = true;
    };
  }, [handleCredential, text, onError]);

  if (!googleSignInConfigured) return null;
  return (
    <div style={{ width: "100%", display: "flex", flexDirection: "column", alignItems: "center" }}>
      <div ref={slot} style={{ width: "100%", display: "flex", justifyContent: "center", minHeight: 44 }} />
      {busy && <p style={{ margin: "4px 0 0", fontSize: 12, color: "#64748b" }}>Connecting Google…</p>}
    </div>
  );
}
