# Payments & memberships (Razorpay)

Intellia360 is a paid platform. Once sales are open, a learner needs a **membership** to use the
student portal: a free trial, a paid plan, or complimentary access from an administrator. Without
one they see only the membership page, which asks them to start a trial. The IntelliaPlay section
is a separate paid add-on. Payments go through Razorpay. The buyer chooses their country (nothing
is guessed), then a currency allowed for it.

| Plan | On sale | What it unlocks (defaults) |
|---|---|---|
| Plus | Yes, marked "Most popular" | Every lesson, quiz and game; AI Tutor 75/day; Learning Path recommendations and Smart Practice; 3x gems |
| Ultra | Yes | All of Plus; AI Tutor 200/day; 500 bonus gems a month; priority support |
| Core | No (kept so it can be brought back) | AI Tutor 30/day; 2x gems |
| IntelliaPlay | Yes, add-on | The `/student/intelliaplay` section. Bought on its own or with any membership |

**Administrators control the plans** at `/admin/plans`:

- which plans are on sale;
- names, descriptions and the feature list shown on `/pricing`;
- the "Most popular" badge and display order;
- each membership's limits: AI Tutor questions a day (or unlimited), Learning Path, gem
  multiplier, monthly bonus gems, priority support.

Limits apply at once to everyone on the plan. Taking a plan off sale stops new purchases; people
already on it keep it until it ends. At least one membership must stay on sale. The shared
defaults in `packages/shared/src/billing/plans.ts` only fill an empty database.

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
   - Optional: `BILLING_GRACE_DAYS` (default 7).
   - Leave `BILLING_ENABLED` unset. Sales are opened from the admin panel (see below);
     `BILLING_ENABLED=false` is only an emergency stop.
4. **Webhook**: Dashboard → Settings → Webhooks → add `https://<api-domain>/api/webhooks/razorpay`.
   Active events: `subscription.*` (authenticated, activated, charged, pending, halted, cancelled,
   completed, paused, resumed, updated), `order.paid`, `payment.captured`, `refund.processed`.
   Nginx must accept it on port 443. Razorpay sends no Origin header, so the API's CSRF check lets
   it through.
5. **Frontend**: deploy the updated CloudFront security-headers policy
   (`deploy/cloudfront/frontend-security-headers.json`). It allows Razorpay Checkout
   (`checkout.razorpay.com`, `api.razorpay.com`, `lumberjack.razorpay.com`). No frontend env
   changes: the API hands the browser the public key id.
6. **Check plans and prices** at `/admin/plans` and `/admin/pricing` before opening sales.

### The sales switch

Sales are opened and closed from `/admin/pricing` → **Open sales** / **Close sales**.

While sales are closed:

- nothing is locked or limited (today's behaviour);
- `/pricing` shows prices with "Available soon";
- checkout refuses;
- nobody is charged.

When sales open, every learner without a membership is locked out of lessons, quizzes, games and
the AI Tutor until they start a trial or buy. To soften launch day, first give existing learners
complimentary access at `/admin/memberships` → *Complimentary access* → **All students and
parents** (for example, 30 days of Plus).

`BILLING_ENABLED=false` on the server is an emergency stop: sales stay closed and the admin switch
is disabled. `BILLING_ENABLED=true` only means "open" until an administrator first uses the switch.

### Managing customers (`/admin/memberships`)

- **Cancel at period end**: stops renewal; access continues to the end of the paid period.
- **End access now**: cancels on Razorpay and ends access immediately. It doesn't refund; refunds
  are on `/admin/payments`.
- **Extend…**: free extra days from the end of the customer's current access, recorded as
  complimentary grants. Razorpay billing is untouched.
- **Change plan…**: a different level from the next renewal, as the customer could do themselves.
- **Complimentary access**: for one learner by email, or for every student and parent account at
  once. Revoke individual grants from the list.

### Accounts with full access (demo accounts)

For demo, review or staff accounts that should use the whole student portal without buying:
every page, IntelliaPlay, Smart Practice and the AI Tutor with no daily limit (what an
administrator gets), and **every grade**: a grade picker in the student header switches the
whole portal between Grade 1 and Grade 12.

**From the admin panel** (no server access needed): Admin → Students →

- **Add Student** → tick **Full access (demo account)**, or
- **Edit** on an existing student → tick or untick **Full access (demo account)**.

Demo accounts carry a **Demo** tag in the student list. Turning the switch off returns the account
to a normal learner, who needs a membership again.

**From the server**, for several accounts at once:

```bash
# Run on: EC2 as intellia (or anywhere with the production DATABASE_URL)
cd /srv/intellia360/current
npm run accounts:full-access -- --email demo1@example.com --name "Demo One" \
                                --email demo2@example.com --name "Demo Two"
```

- A missing account is created as a student (`--role PARENT` for parents) with a verified email,
  a random password printed once, and starts in Grade 1 (`--grade grade7` to choose).
- An existing student or parent account keeps its password and grade and gets full access.
- `--dry-run` shows what would happen without writing anything. Re-running changes nothing.
- Staff roles (teacher, editor, admin) never need a membership and are skipped.
- Accounts the first version of this script set up got complimentary grants (Ultra and
  IntelliaPlay until 2099) instead; they still work and are listed at `/admin/memberships`. Tick
  Full access on them too for the grade picker.

## How a purchase works

1. `/pricing` → "Choose …" → `/student/membership?buy=PLUS&interval=ANNUAL&seats=2`. Signed-out
   visitors go through `/login` and come back to it.
2. `POST /api/billing/checkout` validates the plan, learners and currency, and works out the
   amount from the price book. It then creates a Razorpay **subscription** (auto-renew; one
   immutable Razorpay plan per price version and seat count, created on demand) or an **order**
   (pay once). The buyer must also choose each learner's grade on the buy form. The grade is
   saved to the learner's profile (`StudentProfile.grade`, the same field the Profile page and
   `/admin/students` → Edit change) once Razorpay accepts the purchase, so an abandoned payment
   still keeps the grade the buyer chose. The API accepts a request without `grades` only so a
   page cached from before this change keeps working.
3. Razorpay Checkout opens in the browser. On success, `POST /api/billing/verify` checks the
   signature against the id the API stored and re-reads the purchase from Razorpay.
4. Webhooks confirm the same thing independently and handle every later renewal, failure,
   cancellation and refund. Deliveries are idempotent (`x-razorpay-event-id`). Out-of-order events
   are safe because the subscription is always re-fetched.

Access is computed from the purchases each time it's asked (`lib/billing/access.ts`):

- **Active**: until the period end, plus 2 days while Razorpay renews.
- **Failed renewal** (`PENDING`): the grace period.
- **Cancelled**: to the end of the period already paid for.
- **Halted, expired or refunded**: no access (the learner sees the membership page).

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
