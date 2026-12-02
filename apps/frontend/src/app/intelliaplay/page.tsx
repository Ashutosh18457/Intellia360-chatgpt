import type { Metadata } from "next";
import Link from "next/link";
import SiteHeader from "@/components/common/SiteHeader";
import SiteFooter from "@/components/common/SiteFooter";
import { gameImage, INTELLIAPLAY_GAMES } from "@/lib/intelliaplay-games";
import "@/styles/site-pages.css";

export const metadata: Metadata = {
  title: "IntelliaPlay — Math Games & Challenges | Intellia360",
  description:
    "IntelliaPlay turns maths practice into a game — daily quizzes, practice challenges, a quest map, XP, gems, streaks, badges and a leaderboard.",
};

export default function IntelliaPlayPage() {
  return (
    <main className="site-page">
      <SiteHeader />

      {/* HERO */}
<section
  className="site-hero intelliaplay-hero"
  aria-labelledby="play-title"
>        <div className="site-container site-hero-grid">
          <div>
            <span className="site-eyebrow">🎮 GAME-BASED MATH PRACTICE</span>

            <h1 id="play-title">
              Play Math.
              <br />
              <span>Level Up for Real.</span>
            </h1>

            <p className="site-lead">
              IntelliaPlay is the play side of Intellia360 — quick challenges, daily
              quizzes, streaks, gems and badges that turn practice into something
              students want to come back to.
            </p>

            <div className="site-hero-actions">
              <Link href="/register" className="site-btn site-btn--primary">
                Start Playing →
              </Link>
              <a href="#game-modes" className="site-btn site-btn--ghost">
                Explore Game Modes ↓
              </a>
            </div>

            <ul className="site-hero-points" aria-label="Highlights">
              <li> Daily streaks</li>
              <li> XP &amp; levels</li>
              <li> Unlockable badges</li>
            </ul>
          </div>

          <div className="site-hero-visual" aria-hidden="true">
            <div className="site-visual-card play-card">
              <div className="play-card-head">
                <span className="play-card-tag">DAILY CHALLENGE</span>
                <span className="play-card-count">Question 3 of 5</span>
              </div>
              <div className="play-card-progress">
                <span />
              </div>
              <p className="play-card-question">What is ¾ of 20?</p>
              <div className="play-card-options">
                <span>10</span>
                <span>12</span>
                <span className="is-correct">15 ✓</span>
                <span>18</span>
              </div>
              <div className="play-card-reward">
                <span>Correct — nice work!</span>
                <strong>+25 XP</strong>
              </div>
            </div>

            <div className="site-visual-chip is-top">
              <span className="chip-icon is-orange"></span>
              <span>
                <strong>7-day streak</strong>
                <small>Keep it going!</small>
              </span>
            </div>

            <div className="site-visual-chip is-bottom">
              <span className="chip-icon">★</span>
              <span>
                <strong>Badge unlocked</strong>
                <small>New achievement</small>
              </span>
            </div>
          </div>
        </div>
      </section>

      {/* INTELLIA GAMES: shown here, played in the student portal (IntelliaPlay add-on). */}
      <section className="intelliaplay-games-section" id="game-modes" aria-labelledby="games-title">
        <div className="intelliaplay-games-head">
          <h2 id="games-title">Choose your next adventure</h2>
          <p>Ten games, played inside your Intellia360 account. Sign in to play.</p>
        </div>
        <ul className="intelliaplay-games-grid">
          {INTELLIAPLAY_GAMES.map((game) => (
            <li key={game.slug} className="intelliaplay-game-card">
              {/* eslint-disable-next-line @next/next/no-img-element -- hosted on the games site */}
              <img src={gameImage(game.slug)} alt="" loading="lazy" />
              <div className="intelliaplay-game-body">
                <span className="intelliaplay-game-topic">{game.topic}</span>
                <h3>{game.name}</h3>
                <p>{game.blurb}</p>
                <Link
                  href={`/login?next=${encodeURIComponent(`/student/intelliaplay?game=${game.slug}`)}`}
                  className="intelliaplay-game-play"
                >
                  Sign in to play →
                </Link>
              </div>
            </li>
          ))}
        </ul>
      </section>

      <SiteFooter />
    </main>
  );
}
