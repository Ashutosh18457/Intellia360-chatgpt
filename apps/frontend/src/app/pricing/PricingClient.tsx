"use client";

/**
 * Public pricing page: the membership plans on sale (as administrators
 * configure them) and the IntelliaPlay add-on, priced for the country the
 * buyer chooses, for 1–4 learners. No country is assumed: prices appear once
 * the buyer picks theirs.
 *
 * Buying happens on /student/membership (signed in). The plan buttons link
 * there with the choice in the query string; a signed-out visitor goes through
 * /login and comes back to it.
 */
import React, { useState } from "react";
import Link from "next/link";
import {
  comparisonRows,
  type BillingInterval,
  type PlanConfig,
  type PlanTier,
} from "@intellia360/shared/billing/plans";
import { currencyExponent, formatMoney } from "@intellia360/shared/billing/currencies";
import { getCountry } from "@intellia360/shared/billing/countries";
import type { BillingCatalog } from "@intellia360/shared/types/api/billing";
import RegionPicker from "@/components/billing/RegionPicker";
import { useCatalog } from "@/components/billing/useCatalog";
import { planTotal, viewerLocale } from "@/lib/billing";
import "@/styles/billing.css";

/** Largest saving of annual over 12 monthly payments, in whole percent. */
function annualSaving(catalog: BillingCatalog): number {
  let best = 0;
  for (const plan of catalog.plans) {
    const monthly = catalog.prices.find((p) => p.tier === plan.tier && p.interval === "MONTHLY")?.amountMinor;
    const annual = catalog.prices.find((p) => p.tier === plan.tier && p.interval === "ANNUAL")?.amountMinor;
    if (monthly && annual) best = Math.max(best, Math.floor((1 - annual / (monthly * 12)) * 100));
  }
  return best;
}

/** A year's price per month, kept to whole units when the price itself is whole (₹249, not ₹249.91). */
function perMonth(totalMinor: number, currency: string): number {
  const unit = 10 ** currencyExponent(currency);
  const monthly = Math.floor(totalMinor / 12);
  return totalMinor % unit === 0 ? Math.floor(monthly / unit) * unit : monthly;
}

function buyHref(tier: PlanTier, interval: BillingInterval, seats: number, trial = false) {
  return `/student/membership?buy=${tier}&interval=${interval}&seats=${seats}${trial ? "&trial=1" : ""}`;
}

function Price({
  catalog,
  tier,
  interval,
  seats,
}: {
  catalog: BillingCatalog;
  tier: PlanTier;
  interval: BillingInterval;
  seats: number;
}) {
  if (!catalog.country) return <p className="pricing-amount pricing-choose">Choose your country to see the price</p>;
  const total = planTotal(catalog, tier, interval, seats);
  if (total === null || !catalog.currency) return <p className="pricing-amount pricing-choose">Not available in your country yet</p>;
  const locale = viewerLocale();
  return (
    <>
      <p className="pricing-amount">
        {formatMoney(total, catalog.currency, locale)}
        <span>/{interval === "MONTHLY" ? "month" : "year"}</span>
      </p>
      <p className="pricing-amount-note">
        {interval === "ANNUAL" ? `About ${formatMoney(perMonth(total, catalog.currency), catalog.currency, locale)} a month · ` : ""}
        {seats === 1 ? "1 learner" : `${seats} learners`}
      </p>
    </>
  );
}

export default function PricingClient() {
  const { catalog, error, loading, setCountry, setCurrency } = useCatalog();
  const [interval, setBillingInterval] = useState<BillingInterval>("ANNUAL");
  const [seats, setSeats] = useState(1);
  const saving = catalog ? annualSaving(catalog) : 0;
  const onSale = catalog?.billingEnabled === true && catalog.currency !== null;
  const trialDays = catalog?.trialDays ?? 0;
  const maxSeats = catalog?.maxSeats ?? 4;
  const memberships: PlanConfig[] = catalog?.plans.filter((p) => p.product === "MEMBERSHIP") ?? [];
  const addon = catalog?.plans.find((p) => p.tier === "INTELLIAPLAY");
  const rows = comparisonRows(memberships);
  const countryName = getCountry(catalog?.country)?.name;

  return (
    <>
      {/* HERO + CONTROLS */}
      <section className="site-hero pricing-hero" aria-labelledby="pricing-title">
        <div className="site-container">
          <div className="pricing-hero-head">
            <span className="site-eyebrow">💳 MEMBERSHIPS</span>
            <h1 id="pricing-title">
              Choose your plan. <span>{trialDays > 0 ? `Start with ${trialDays} days free.` : "Start learning today."}</span>
            </h1>
            <p className="site-lead">
              A membership unlocks every lesson, quiz and game, the AI Tutor and a Learning Path that adapts to your
              child. IntelliaPlay is a separate add-on.
            </p>
          </div>

          <div className="pricing-controls" aria-label="Pricing options">
            {catalog && !catalog.country && (
              <p className="pricing-step">
                <strong>Step 1:</strong> choose the country you are paying from. Prices and payment options depend on it.
              </p>
            )}
            <RegionPicker
              idPrefix="pricing"
              country={catalog?.country ?? null}
              currency={catalog?.currency ?? null}
              allowedCurrencies={catalog?.allowedCurrencies ?? []}
              onCountryChange={setCountry}
              onCurrencyChange={setCurrency}
              disabled={!catalog}
            />

            {catalog?.country && (
              <>
                <div className="pricing-controls-row">
                  <div className="billing-toggle" role="group" aria-label="Billing period">
                    <button type="button" aria-pressed={interval === "MONTHLY"} onClick={() => setBillingInterval("MONTHLY")}>
                      Monthly
                    </button>
                    <button type="button" aria-pressed={interval === "ANNUAL"} onClick={() => setBillingInterval("ANNUAL")}>
                      Annually{saving > 0 && <small>save up to {saving}%</small>}
                    </button>
                  </div>

                  <div className="billing-stepper" aria-label="Number of learners">
                    <span>Learners</span>
                    <button type="button" aria-label="One fewer learner" disabled={seats <= 1} onClick={() => setSeats((n) => n - 1)}>
                      −
                    </button>
                    <output aria-live="polite">{seats}</output>
                    <button
                      type="button"
                      aria-label="One more learner"
                      disabled={seats >= maxSeats}
                      onClick={() => setSeats((n) => n + 1)}
                    >
                      +
                    </button>
                  </div>
                </div>

                <p className="pricing-family-note">
                  📍 Prices for <strong>{countryName}</strong>
                  {catalog.currency ? ` in ${catalog.currency}` : ""}.
                  {catalog.cardRequired ? " Outside India, memberships are paid by card." : " Pay by card, UPI or netbanking."}
                </p>
                {catalog.familyDiscountPercent > 0 && (
                  <p className="pricing-family-note">
                    👨‍👩‍👧 Family pricing: every learner after the first is {catalog.familyDiscountPercent}% off. Buying for more
                    than {maxSeats}? <Link href="/support">Contact us</Link>.
                  </p>
                )}
                {trialDays > 0 && (
                  <p className="pricing-family-note">
                    🎁 Every membership starts with a {trialDays}-day free trial.{" "}
                    {catalog.cardRequired ? "A card is needed to start it" : "A card or UPI Autopay is needed to start it"}, but
                    nothing is charged until the trial ends — cancel before then and you pay nothing. One trial per learner.
                  </p>
                )}
                {!catalog.currency && <p className="pricing-alert">Memberships are not available in this country yet.</p>}
              </>
            )}
            {catalog && !catalog.billingEnabled && <p className="pricing-alert">Memberships open soon.</p>}
            {error && <p className="pricing-alert">{error}</p>}
          </div>
        </div>
      </section>

      {/* PLANS */}
      <section className="site-section pricing-plans" aria-label="Membership plans" aria-busy={loading}>
        <div className="site-container">
          <div className={`pricing-grid pricing-grid--${Math.min(Math.max(memberships.length, 1), 4)}`}>
            {memberships.map((plan) => (
              <article key={plan.tier} className={`pricing-card${plan.featured ? " is-featured" : ""}`}>
                {plan.featured && <span className="pricing-badge">Most popular</span>}
                <h2>{plan.name}</h2>
                <p className="pricing-tagline">{plan.tagline}</p>

                {catalog ? (
                  <>
                    <Price catalog={catalog} tier={plan.tier} interval={interval} seats={seats} />
                    {trialDays > 0 && catalog.country && <p className="pricing-trial">🎁 {trialDays}-day free trial</p>}
                  </>
                ) : (
                  <p className="pricing-amount pricing-skeleton">&nbsp;</p>
                )}

                <ul className="pricing-list">
                  {plan.highlights.map((h) => (
                    <li key={h}>{h}</li>
                  ))}
                </ul>

                {!catalog?.country ? (
                  <a href="#pricing-title" className="site-btn site-btn--ghost pricing-cta">
                    Choose your country first
                  </a>
                ) : onSale ? (
                  <Link
                    href={buyHref(plan.tier, interval, seats, trialDays > 0)}
                    className={`site-btn ${plan.featured ? "site-btn--primary" : "site-btn--ghost"} pricing-cta`}
                  >
                    {trialDays > 0 ? `Start ${trialDays}-day free trial` : `Choose ${plan.name}`}
                  </Link>
                ) : (
                  <span className="site-btn site-btn--ghost pricing-cta is-disabled" aria-disabled="true">
                    Available soon
                  </span>
                )}
              </article>
            ))}
          </div>

          {/* INTELLIAPLAY ADD-ON */}
          {addon && (
            <article className="pricing-addon" id="intelliaplay" aria-labelledby="addon-title">
              <div>
                <span className="site-kicker">Add-on</span>
                <h2 id="addon-title">🎮 {addon.name}</h2>
                <p>{addon.tagline}</p>
                <ul className="pricing-list">
                  {addon.highlights.map((h) => (
                    <li key={h}>{h}</li>
                  ))}
                </ul>
              </div>
              <div className="pricing-addon-buy">
                {catalog ? (
                  <Price catalog={catalog} tier="INTELLIAPLAY" interval={interval} seats={seats} />
                ) : (
                  <p className="pricing-amount pricing-skeleton">&nbsp;</p>
                )}
                {catalog?.country && onSale ? (
                  <Link href={buyHref("INTELLIAPLAY", interval, seats)} className="site-btn site-btn--primary pricing-cta">
                    Add {addon.name}
                  </Link>
                ) : (
                  <span className="site-btn site-btn--ghost pricing-cta is-disabled" aria-disabled="true">
                    {catalog?.country ? "Available soon" : "Choose your country first"}
                  </span>
                )}
              </div>
            </article>
          )}
        </div>
      </section>

      {/* COMPARISON */}
      {memberships.length > 1 && (
        <section className="site-section is-white" aria-labelledby="compare-title">
          <div className="site-container">
            <div className="site-section-head">
              <span className="site-kicker">Compare</span>
              <h2 id="compare-title">
                What each plan <span>includes</span>
              </h2>
            </div>
            <div className="pricing-table-wrap">
              <table className="pricing-table">
                <thead>
                  <tr>
                    <th scope="col">Feature</th>
                    {memberships.map((p) => (
                      <th scope="col" key={p.tier}>
                        {p.name}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.label}>
                      <th scope="row">{row.label}</th>
                      {memberships.map((p) => {
                        const v = row.values[p.tier];
                        return (
                          <td key={p.tier}>
                            {v === true ? (
                              <span className="pricing-yes" aria-label="Included">✓</span>
                            ) : v === false || v === undefined ? (
                              <span className="pricing-no" aria-label="Not included">—</span>
                            ) : (
                              v
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </section>
      )}

      {/* FAQ */}
      <section className="site-section" aria-labelledby="pricing-faq-title">
        <div className="site-container">
          <div className="site-section-head">
            <span className="site-kicker">Questions</span>
            <h2 id="pricing-faq-title">
              Memberships, <span>answered</span>
            </h2>
          </div>
          <div className="site-faq">
            <details>
              <summary>Do I need a membership to use Intellia360?</summary>
              <p>
                Yes. Lessons, quizzes, games and the AI Tutor are part of a membership.
                {trialDays > 0 ? ` Every learner can try it free for ${trialDays} days first.` : ""} Schools: ask us about
                access for your students.
              </p>
            </details>
            <details>
              <summary>How does the free trial work?</summary>
              <p>
                Choose a plan and start the {trialDays || 3}-day free trial. To start it you set up a payment method — a
                card, or in India a card or UPI Autopay — and Razorpay makes a small check that is refunded straight away.
                Nothing is charged during the trial. When it ends, the plan&apos;s price for your country is charged and
                the membership renews until you cancel. Cancel on your membership page before the trial ends and you
                won&apos;t be charged. Each learner can have one free trial.
              </p>
            </details>
            <details>
              <summary>Can I cancel any time?</summary>
              <p>
                Yes. Cancel from your membership page and the plan simply won&apos;t renew. You keep everything you paid
                for until the end of the current month or year.
              </p>
            </details>
            <details>
              <summary>What is the difference between auto-renew and pay once?</summary>
              <p>
                Auto-renew charges your card or UPI mandate at the start of each month or year until you cancel. Pay once
                covers one month or one year with a single payment and never charges you again; you can buy another
                period whenever you like.
              </p>
            </details>
            <details>
              <summary>How does family pricing work?</summary>
              <p>
                Each child links their own account to yours with a short code from their membership page. You then buy
                one plan for up to {maxSeats} children; every child after the first gets the family discount.
              </p>
            </details>
            <details>
              <summary>Why do you ask for my country?</summary>
              <p>
                Prices, currencies and payment methods depend on where you pay from. Buyers in India pay in Indian rupees
                and can use UPI. Elsewhere you pay by card, in your local currency where we list one, or in US dollars.
              </p>
            </details>
            <details>
              <summary>Is IntelliaPlay included in a membership?</summary>
              <p>
                No. IntelliaPlay is a separate add-on: buy it on its own or together with any membership, for the
                children you choose.
              </p>
            </details>
            <details>
              <summary>Is my payment secure?</summary>
              <p>
                Payments are handled by Razorpay. Your card and UPI details go straight to Razorpay and are never stored
                by Intellia360. Questions about a payment? <Link href="/support">Contact support</Link>.
              </p>
            </details>
          </div>
        </div>
      </section>
    </>
  );
}
