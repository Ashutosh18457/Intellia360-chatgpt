# Payments & memberships (Razorpay)

Memberships on Intellia360: every lesson and game is
free, and a membership adds more. The IntelliaPlay section is a separate paid
add-on. Payments go through Razorpay. The buyer picks a country, then a
currency allowed for it.

| Level / product | What it adds | Set in |
|---|---|---|
| Free | All lessons, notes, videos, lesson tests, Daily Quiz, Practice Quizzes, Achievements, Leaderboard, assignments; AI Tutor 5/day; Learning Path progress | — |
| Core | AI Tutor 30/day; Learning Path recommendations and Smart Practice; 2x gems | `packages/shared/src/billing/plans.ts` |
| Plus | AI Tutor 75/day; 3x gems | 〃 |
| Ultra | AI Tutor 200/day; 3x gems; 500 bonus gems a month; priority support | 〃 |
| IntelliaPlay | The `/student/intelliaplay` section. Bought on its own or with any level | 〃 |

Gem multipliers apply to gems only, never XP, because the leaderboard ranks by XP.

**Prices** are set by an administrator at `/admin/pricing`: one learner, per plan, monthly and
annual, per currency. Each learner after the first gets the family discount (default 25%, up to 4
learners per purchase). An empty price book is seeded with `DEFAULT_PRICE_BOOK` in INR, USD, EUR,
GBP, AED, SGD, AUD and CAD. A price change applies to new purchases only.

**Currencies**: India pays in INR only. Everyone else pays in their own currency if it's priced,
or in USD. Prices follow the country the buyer picks on `/pricing` and the membership page.

**Payment methods**: outside India, Razorpay Checkout shows **cards only**, for a trial and for
any purchase. In India, buyers can use a card, UPI, UPI Autopay or netbanking.

**Free trial (memberships only)**:

- Core, Plus and Ultra start with a free trial: 3 days by default, set at `/admin/pricing`;
  0 turns trials off.
- The buyer sets up a payment method up front: a card outside India; a card or UPI Autopay in
  India. Razorpay makes a small check (₹5 for Indian cards) and refunds it.
- The subscription's billing starts when the trial ends (Razorpay `start_at`). Cancelling during
  the trial means nothing is ever charged, and the trial still runs to its end.
- One trial per learner, ever. Any purchase of a membership that started counts as using it.
- If the first charge after a trial fails, access ends straight away. The grace period is only
  for members who have paid before.
- IntelliaPlay and pay-once purchases have no trial.

**Step-by-step Razorpay setup** (keys, webhooks, test plan, go-live):
[RAZORPAY-SETUP-GUIDE.md](RAZORPAY-SETUP-GUIDE.md).

## Where things are

| | |
|---|---|
| Rules, limits, family maths | `packages/shared/src/billing/` (`plans.ts`, `currencies.ts`, `countries.ts`) |
| API types | `packages/shared/src/types/api/billing.ts` |
| Backend logic | `apps/backend/src/lib/billing/` (one file per concern; `billing.test.ts` covers it) |
| Payer API | `/api/billing/{catalog,me,checkout,verify}`, `/api/billing/subscriptions/[id]/{cancel,change}`, `/api/billing/family/*` |
| Learner access | `/api/student/membership`, `/api/student/intelliaplay` |
| Webhook | `POST /api/webhooks/razorpay` |
| Admin API | `/api/admin/billing/{prices,subscriptions,grants,reconcile}`, `/api/admin/payments/[id]/refund` |
| Pages | `/pricing` (public), `/student/membership`, `/student/intelliaplay`, `/admin/pricing`, `/admin/memberships`, `/admin/payments` |
| Data | Prisma models `PlanPrice`, `BillingSettings`, `BillingProfile`, `FamilyLink`, `FamilyLinkCode`, `MembershipSubscription`, `MembershipGrant`, `WebhookEvent`, `UsageCounter`; new optional fields on `Payment` |

## Going live

The full walk-through, with every Dashboard click, is [RAZORPAY-SETUP-GUIDE.md](RAZORPAY-SETUP-GUIDE.md).
In short:

1. **Razorpay account**: complete KYC. Ask Razorpay to enable **Subscriptions** and, for non-INR
   currencies, **International payments** (cards, with a purpose code). Razorpay also checks that
   the website has Terms, Privacy, Refund/Cancellation and Contact pages.
2. **Database**: `npm run prisma:push` against production (MongoDB has no migrations). This creates
   the new collections and indexes. Existing data is untouched.
3. **Backend env** (EC2 / GitHub Actions secrets). See `apps/backend/.env.example`:
   - `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`: Dashboard → Account & Settings → API Keys.
   - `RAZORPAY_WEBHOOK_SECRET`: the secret you type when adding the webhook (step 4).
   - `BILLING_ENABLED=true`: the launch switch (see below).
   - Optional: `BILLING_GRACE_DAYS` (default 7).
4. **Webhook**: Dashboard → Settings → Webhooks → add `https://<api-domain>/api/webhooks/razorpay`.
   Active events: `subscription.*` (authenticated, activated, charged, pending, halted, cancelled,
   completed, paused, resumed, updated), `order.paid`, `payment.captured`, `refund.processed`.
   Nginx must accept it on port 443. Razorpay sends no Origin header, so the API's CSRF check lets
   it through.
5. **Frontend**: deploy the updated CloudFront security-headers policy
   (`deploy/cloudfront/frontend-security-headers.json`). It allows Razorpay Checkout
   (`checkout.razorpay.com`, `api.razorpay.com`, `lumberjack.razorpay.com`). No frontend env
   changes: the API hands the browser the public key id.
6. **Check prices** at `/admin/pricing` before switching sales on.

### The `BILLING_ENABLED` switch

While it is anything but `true`:

- nothing is locked or limited (today's behaviour);
- `/pricing` shows prices with "Available soon";
- checkout refuses;
- nobody is charged.

When it becomes `true`, learners without a plan drop to Free. To soften launch day, give existing
learners a complimentary period at `/admin/memberships` → Complimentary access (for example,
30 days of Plus).

## How a purchase works

1. `/pricing` → "Choose …" → `/student/membership?buy=PLUS&interval=ANNUAL&seats=2`. Signed-out
   visitors go through `/login` and come back to it.
2. `POST /api/billing/checkout` validates the plan, learners and currency, and works out the
   amount from the price book. It then creates a Razorpay **subscription** (auto-renew; one
   immutable Razorpay plan per price version and seat count, created on demand) or an **order**
   (pay once).
3. Razorpay Checkout opens in the browser. On success, `POST /api/billing/verify` checks the
   signature against the id the API stored and re-reads the purchase from Razorpay.
4. Webhooks confirm the same thing independently and handle every later renewal, failure,
   cancellation and refund. Deliveries are idempotent (`x-razorpay-event-id`). Out-of-order events
   are safe because the subscription is always re-fetched.

Access is computed from the purchases each time it's asked (`lib/billing/access.ts`):

- **Active**: until the period end, plus 2 days while Razorpay renews.
- **Failed renewal** (`PENDING`): the grace period.
- **Cancelled**: to the end of the period already paid for.
- **Halted, expired or refunded**: Free.

Rules that come from Razorpay or RBI:

- Indian card/UPI mandates auto-debit only up to **₹15,000 a charge**. A larger INR auto-renew
  checkout is refused with "Pay once" offered instead; `/admin/pricing` warns when a price crosses
  this limit.
- Razorpay cannot change subscriptions set up with **UPI or e-mandate**. "Change plan" then tells
  the payer to cancel and buy again. Card subscriptions change at the next renewal.
- Refunds: `/admin/payments` → Refund (full amount). The refund is a new REFUNDED ledger row, and
  the access it paid for ends immediately. Refunds made in the Razorpay Dashboard arrive by webhook
  and are recorded the same way.

Revenue KPIs keep summing `Payment.amount`, which stays in whole rupees. Foreign-currency payments
store Razorpay's INR equivalent there, and their own amount in `amountMinor` + `currency`.

## Testing with Razorpay test mode

- Use `rzp_test_…` keys. The test cards are `4718 6091 0820 4366` (Indian Visa) and
  `5104 0155 5555 5558` (international Mastercard), with any CVV and a future expiry.
- To end a trial early or simulate a renewal, open the subscription in the Dashboard and click
  **Charge this now** (*Charge as Success* / *Charge as Failure*). Test card tokens expire after
  3 days.
- To get webhooks on a laptop, tunnel `localhost:4000` (`cloudflared tunnel --url http://localhost:4000`
  or ngrok) and point a test-mode webhook at `<tunnel>/api/webhooks/razorpay`.
- If a webhook was missed, `/admin/memberships` → **Sync with Razorpay** re-reads every open
  purchase. A payer's own page also re-syncs their purchases hourly.
- Unit tests: `npm test` (`apps/backend/src/lib/billing/billing.test.ts`).

## Not built yet

- The IntelliaPlay section is a locked or unlocked shell. Its games still need to be built. Game
  API routes must call `requireIntelliaPlay()` from `lib/billing/guards.ts`.
- Plan changes take effect at the next renewal. There is no mid-period prorated upgrade.
- The trial sends a "trial started" email and notification showing the end date and the price.
  There is no second reminder just before it ends:
  - Indian banks send their own pre-debit notice 24 hours ahead;
  - card issuers abroad don't;
  - a reminder needs a scheduled job.
- A trial is limited to one per learner account. Someone who opens new accounts can get new
  trials; matching cards across accounts isn't done.
- GST invoices come from Razorpay's own receipts, not a custom invoice PDF.
- No scheduled reconciliation job. Use the admin "Sync with Razorpay" button, or call
  `POST /api/admin/billing/reconcile` from a cron with an admin session.
