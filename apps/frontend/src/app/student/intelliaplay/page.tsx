"use client";

/**
 * /student/intelliaplay — the IntelliaPlay section, a separately paid add-on.
 *
 * Without the add-on the learner sees what it is, its price in their currency
 * and a way to buy it. With it (or while billing is switched off) the section
 * opens on the games, each played inside the page. The API checks the same
 * thing: GET /api/student/intelliaplay answers 402 without the add-on.
 *
 * ?game=<slug> opens one game straight away (the public page's "Sign in to play").
 */
import React, { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { defaultPlan } from "@intellia360/shared/billing/plans";
import { formatMoney } from "@intellia360/shared/billing/currencies";
import { apiFetch } from "@/lib/api";
import { planTotal, viewerLocale } from "@/lib/billing";
import { useCatalog } from "@/components/billing/useCatalog";
import { findGame, gameImage, gameUrl, INTELLIAPLAY_GAMES, type IntelliaPlayGame } from "@/lib/intelliaplay-games";
import styles from "./intelliaplay.module.css";

type Gate = { state: "loading" } | { state: "open"; endsAt: string | null; billingEnabled: boolean } | { state: "locked" } | { state: "error" };

/** Reports ?game= (its own component: useSearchParams needs a Suspense boundary). */
function GameParam({ onGame }: { onGame: (game: IntelliaPlayGame) => void }) {
  const game = findGame(useSearchParams().get("game"));
  useEffect(() => {
    if (game) onGame(game);
  }, [game, onGame]);
  return null;
}

function GamePlayer({ game, onClose }: { game: IntelliaPlayGame; onClose: () => void }) {
  return (
    <section className={styles.player} aria-label={game.name}>
      <div className={styles.playerBar}>
        <button type="button" className={styles.secondary} onClick={onClose}>
          ← All games
        </button>
        <h2 className={styles.cardTitle}>{game.name}</h2>
      </div>
      <iframe
        key={game.slug}
        className={styles.playerFrame}
        src={gameUrl(game.slug)}
        title={game.name}
        allow="fullscreen; gamepad; autoplay"
        allowFullScreen
        referrerPolicy="strict-origin-when-cross-origin"
      />
    </section>
  );
}

export default function IntelliaPlaySectionPage() {
  const [gate, setGate] = useState<Gate>({ state: "loading" });
  const [playing, setPlaying] = useState<IntelliaPlayGame | null>(null);
  const { catalog } = useCatalog();

  useEffect(() => {
    let live = true;
    apiFetch("/api/student/intelliaplay", { cache: "no-store" })
      .then(async (res) => {
        const json = await res.json().catch(() => null);
        if (!live) return;
        if (res.status === 402) setGate({ state: "locked" });
        else if (res.ok && json?.success) {
          setGate({ state: "open", endsAt: json.data?.endsAt ?? null, billingEnabled: json.data?.billingEnabled === true });
        } else setGate({ state: "error" });
      })
      .catch(() => live && setGate({ state: "error" }));
    return () => {
      live = false;
    };
  }, []);

  // The add-on as administrators describe it (the shared default until the catalog loads).
  const addon = catalog?.plans.find((p) => p.tier === "INTELLIAPLAY") ?? defaultPlan("INTELLIAPLAY");
  const monthly = catalog?.currency ? planTotal(catalog, "INTELLIAPLAY", "MONTHLY", 1) : null;
  const annual = catalog?.currency ? planTotal(catalog, "INTELLIAPLAY", "ANNUAL", 1) : null;

  return (
    <div className={styles.page}>
      <Suspense fallback={null}>
        <GameParam onGame={setPlaying} />
      </Suspense>

      <section className={styles.hero}>
        <span className={styles.eyebrow}>🎮 IntelliaPlay</span>
        <h1 className={styles.title}>IntelliaPlay</h1>
        <p className={styles.lead}>{addon.tagline}</p>
      </section>

      {gate.state === "loading" && <p className={styles.muted}>Checking your access…</p>}

      {gate.state === "error" && (
        <p className={styles.muted}>IntelliaPlay couldn&apos;t be opened right now. Please refresh the page to try again.</p>
      )}

      {gate.state === "locked" && (
        <section className={styles.lockCard} aria-labelledby="play-locked-title">
          <div className={styles.lockIcon} aria-hidden="true">🔒</div>
          <h2 id="play-locked-title" className={styles.cardTitle}>IntelliaPlay is an add-on</h2>
          <p className={styles.muted}>
            It isn&apos;t part of the Plus or Ultra memberships. Get it on its own or alongside any membership,
            for yourself or for each child you choose.
          </p>
          {!catalog?.country && (
            <p className={styles.muted}>Choose your country on the membership page to see the price.</p>
          )}
          {catalog?.currency && monthly !== null && annual !== null && (
            <p className={styles.price}>
              {formatMoney(monthly, catalog.currency, viewerLocale())}/month
              <span> or {formatMoney(annual, catalog.currency, viewerLocale())}/year</span>
            </p>
          )}
          <div className={styles.actions}>
            <Link href="/student/membership?buy=INTELLIAPLAY&interval=ANNUAL" className={styles.primary}>
              Get IntelliaPlay
            </Link>
            <Link href="/pricing#intelliaplay" className={styles.secondary}>
              See all plans
            </Link>
          </div>
        </section>
      )}

      {gate.state === "open" && playing && <GamePlayer game={playing} onClose={() => setPlaying(null)} />}

      {gate.state === "open" && !playing && (
        <section className={styles.openCard} aria-labelledby="play-open-title">
          <h2 id="play-open-title" className={styles.cardTitle}>Choose a game</h2>
          {gate.billingEnabled && gate.endsAt && (
            <p className={styles.muted}>Your IntelliaPlay access runs until {new Date(gate.endsAt).toLocaleDateString(viewerLocale())}.</p>
          )}
          <ul className={styles.games}>
            {INTELLIAPLAY_GAMES.map((game) => (
              <li key={game.slug}>
                <button type="button" className={styles.gameCard} onClick={() => setPlaying(game)}>
                  {/* eslint-disable-next-line @next/next/no-img-element -- hosted on the games site */}
                  <img src={gameImage(game.slug)} alt="" loading="lazy" />
                  <span className={styles.gameTopic}>{game.topic}</span>
                  <span className={styles.gameName}>{game.name}</span>
                  <span className={styles.gameBlurb}>{game.blurb}</span>
                  <span className={styles.gamePlay}>Play now →</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
