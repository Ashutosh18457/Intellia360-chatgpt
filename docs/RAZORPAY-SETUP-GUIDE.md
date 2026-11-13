# Razorpay setup guide — keys, webhooks and go-live

This guide takes Intellia360 from "no Razorpay account" to "memberships on sale". It covers the
Razorpay account, test keys, a full test of memberships and the 3-day free trial, then live keys
on the production server.

- **Who does what:** the Razorpay account **Owner or Admin** does steps 1–4 and 7–8. Only those
  roles can see API keys. The developer does steps 5–6 and 9–10.
- **What the code does:** see [PAYMENTS.md](PAYMENTS.md).
- **Server setup:** see [AWS-DEPLOYMENT-GUIDE.md](AWS-DEPLOYMENT-GUIDE.md).

## The four values you will end up with

| Value | Looks like | Where it goes |
|---|---|---|
| Key Id | `rzp_test_…` / `rzp_live_…` | `RAZORPAY_KEY_ID` in the API env file |
| Key Secret | 24 random characters | `RAZORPAY_KEY_SECRET` in the API env file |
| Webhook secret | a string **you** choose (step 5) | `RAZORPAY_WEBHOOK_SECRET` in the API env file **and** the Razorpay webhook form |
Test mode and Live mode each have their own Key Id, Key Secret and webhook. Never mix them.

Selling is switched on and off by an administrator at `/admin/pricing` → **Open sales**, not in
the env file. `BILLING_ENABLED=false` in the env file is only an emergency stop that keeps sales
closed.

All four values go only into the **API** environment:

- **Local:** `apps/backend/.env`.
- **Production:** `/srv/intellia360/shared/.env` on the EC2 server.

None of them goes into the frontend or any `NEXT_PUBLIC_*` variable. The API hands the browser
the Key Id when a checkout starts.

## Before you start

- [ ] **Business documents.** Have these ready:
  - business or personal PAN
  - GSTIN (if registered)
  - bank account for settlements
  - business address proof
  - Aadhaar and PAN of the signatory (Razorpay runs a short video KYC for international payments)
- [ ] **Website live** at `https://www.intelliasg.com`, with these pages linked from the footer.
      Razorpay checks them before giving Live keys.
  - Terms of Service: `/terms` exists.
  - Privacy Policy: `/privacy` exists.
  - Refund & Cancellation policy: `/refund-policy`. It was added on `main` in October 2026; make
    sure that release is deployed before step 7.
  - Contact details: `/support` exists.
- [ ] Prices and tier names agreed. They can still be changed later at `/admin/pricing`.

---

## Step 1 — Create the Razorpay account and activate it

1. Go to `https://dashboard.razorpay.com/signup` and sign up with the business email and mobile number.
2. Choose your business type. Fill in the **activation form**:
   - business details;
   - category: education / online learning;
   - the website URL above;
   - PAN;
   - bank account.
3. Upload the documents Razorpay asks for and submit.
4. Wait for Razorpay to approve the account. **Test mode works straight away**, so carry on with
   steps 4–6 while you wait.

## Step 2 — Turn on Subscriptions (auto-renew and the free trial)

1. In the Dashboard, open **Subscriptions** (left menu, under *Payment Products*).
   - **If you can't see it**, raise a request at Razorpay Support (Dashboard → *Help & Support*)
     asking for Subscriptions to be enabled.
2. Open **Subscriptions → Settings** and switch on:
   - **Cards**: needed for every trial and every buyer outside India.
   - **UPI** (UPI Autopay): lets Indian parents start a trial or subscribe with UPI. It works only
     in INR and only for charges up to ₹15,000.
   - **eMandate** (netbanking mandate): on by default.

Don't create plans in the Dashboard. The API creates its own Razorpay plans from the price book.

Test mode and Live mode are enabled separately: Subscriptions working in Test mode doesn't mean
it is on in Live mode. After going live, `/admin/pricing` → **Check Razorpay** says whether
it is.

## Step 3 — Turn on international cards (buyers outside India)

You need this to sell in USD, GBP, EUR, AED, SGD, AUD or CAD.

1. Dashboard → **Account & Settings** → **International payments** (under *Payment methods*).
2. Select **International Cards** → **Activate**.
3. Follow the on-screen steps:
   - choose the transaction **purpose code** for education services (ask your accountant which one);
   - complete the video KYC.
4. Wait for approval.

**Until this is approved:**

- Indian buyers (INR) are not affected.
- Buyers in other countries can open checkout, but their cards will be declined.

**Effect on buyers:** outside India, the site always opens Razorpay Checkout with the **card
option only**, for the free trial and for every purchase.

## Step 4 — Generate the test keys

1. Log in to the Dashboard and switch the mode toggle at the top to **Test**.
2. Go to **Account & Settings** → **API Keys** (under *Website and app settings*).
3. Click **Generate Key**.
4. A pop-up shows the **Key Id** (`rzp_test_…`) and the **Key Secret**. Download or copy both and
   keep them in your password manager.
   - **Razorpay never shows the secret again.** If you lose it, use *Generate new key* (see
     "Rotating keys" below).
5. Give the developer the Test Key Id and Key Secret over a private channel, not email or chat
   history.

## Step 5 — Create the test webhook

Razorpay tells the API about renewals, failed payments, cancellations and refunds through a
webhook. Without it, a change is only picked up when the payer next opens their membership page,
or when an admin clicks *Sync with Razorpay*.

1. Choose the webhook secret. Any long random string works:

   ```bash
   # Run on: any computer with OpenSSL (Git Bash works on Windows)
   openssl rand -hex 32
   ```

   Keep it. It goes both into the Razorpay webhook form and into `RAZORPAY_WEBHOOK_SECRET`.
2. Pick the URL Razorpay will call. It must be public, HTTPS, port 443; `localhost` is refused.
   - **To test against your laptop**, expose the local API with a tunnel:
     `cloudflared tunnel --url http://localhost:4000`. Use the `https://…trycloudflare.com` address
     it prints.
   - **To test against a deployed API:** `https://<API_DOMAIN>`.
3. Dashboard (still in **Test** mode) → **Account & Settings** → **Webhooks** (under *Website and
   app settings*) → **+ Add New Webhook**.
4. Fill in the form:

   | Field | Value |
   |---|---|
   | Webhook URL | `<the URL from 2>/api/webhooks/razorpay` |
   | Secret | the string from 1 |
   | Alert Email | an address someone reads: Razorpay warns there before disabling a failing webhook |
   | Active Events | see the list below |

   **Active Events:**
   - `subscription.authenticated`, `subscription.activated`, `subscription.charged`,
     `subscription.pending`, `subscription.halted`, `subscription.cancelled`,
     `subscription.completed`, `subscription.paused`, `subscription.resumed`,
     `subscription.updated`
   - `order.paid`, `payment.captured`, `refund.processed`
5. Click **Create Webhook**. If asked for an OTP in Test mode, Razorpay's test OTP is `754081`.

The API's CloudFront distribution forwards all request headers and caches nothing, so Razorpay's
`X-Razorpay-Signature` and `X-Razorpay-Event-Id` headers reach the API unchanged. No AWS change is
needed.

## Step 6 — Test everything in Test mode

Do this on your laptop (or a staging copy) against a **development database**, never the
production one.

1. Put the test values in `apps/backend/.env`:

   ```dotenv
   RAZORPAY_KEY_ID=rzp_test_xxxxxxxxxxxxxx
   RAZORPAY_KEY_SECRET=<test key secret>
   RAZORPAY_WEBHOOK_SECRET=<webhook secret from step 5>
   # BILLING_GRACE_DAYS=7
   ```

2. Create the billing collections in the development database, then start the app:

   ```bash
   # Run on: your computer, in the repository
   npm run prisma:push      # creates the new collections and indexes
   npm run dev              # frontend on :3000, API on :4000
   ```

3. Sign in as the platform admin and open `/admin/pricing`. It should say **Razorpay keys
   configured**. Click **Open sales**. The free-trial length (default 3 days) and the prices are
   set there, and the plans at `/admin/plans`.

4. Sign in as a student or parent and work through these checks:

   | Check | How | Expected |
   |---|---|---|
   | Free trial, India | `/pricing` → Start 3-day free trial → Pay with test card `4718 6091 0820 4366`, any CVV, a future expiry | ₹5 check, refunded; plan shows "Free trial — ends on …"; the student portal unlocks; trial email + notification |
   | Trial converts to paid | Dashboard → Subscriptions → open it → **Charge this now** → *Charge as Success* | Status *Renews on …*; payment in `/admin/payments` |
   | First charge after trial fails | another trial → **Charge this now** → *Charge as Failure* | Access ends at once (no grace period after a trial) |
   | Cancel during trial | Membership page → *Cancel free trial* | "Trial cancelled — access until …", nothing charged |
   | One trial per learner | try a second trial for the same learner | Refused; buying without a trial still works |
   | Card only abroad | choose **United Kingdom** on the membership page → Start trial | Checkout shows only the card option; international test card `5104 0155 5555 5558` |
   | Pay once | Payment → *Pay once* → pay | Pass active until one month/year from today |
   | Refund | `/admin/payments` → *Refund* on that payment | REFUNDED row; access ends |
   | Webhooks | Dashboard → Webhooks → your webhook → recent deliveries | All `200` |

   - **Card tokens expire after 3 days in Test mode**, so charge test subscriptions within 3 days
     of creating them.
   - **Halted:** four failed charges in a row move a subscription to *halted*.
   - **UPI:** for one-time payments Razorpay's test UPI ids are `success@razorpay` and
     `failure@razorpay`.

## Step 7 — Generate the live keys

Do this only once the account is activated (step 1) and the website, with all four policy pages,
is verified. Razorpay verifies a website within about 3 working days. You can see its status
under **Account & Settings** → **Website and app settings**.

1. Switch the Dashboard to **Live** mode.
2. **Account & Settings** → **API Keys** → **Generate Key**.
3. Download or copy the keys and store them safely. You get a `rzp_live_…` Key Id and a new Key
   Secret.

## Step 8 — Create the live webhook

Repeat step 5 in **Live** mode:

- Generate a **new** webhook secret. Don't reuse the test one.
- URL: `https://<API_DOMAIN>/api/webhooks/razorpay`.
- The same Active Events list.

## Step 9 — Put the live values on the server and switch sales on

Run these over Session Manager on the EC2 server (AWS guide, section 7.6).

1. Edit the API env file:

   ```bash
   # Run on: EC2 as intellia
   nano /srv/intellia360/shared/.env
   ```

   Add or change these lines:

   ```dotenv
   RAZORPAY_KEY_ID=rzp_live_xxxxxxxxxxxxxx
   RAZORPAY_KEY_SECRET=<live key secret>
   RAZORPAY_WEBHOOK_SECRET=<live webhook secret>
   ```

   If the file has a `BILLING_ENABLED=false` line from an older template, delete it: it keeps sales
   closed and disables the admin switch.

2. Make sure the release that contains billing is deployed (the *Backend* workflow on `main`).
   Then create the new collections once:

   ```bash
   # Run on: EC2 as intellia
   cd /srv/intellia360/current && npm run db:indexes
   pm2 restart intellia360-api
   ```

3. Deploy the frontend (the *Frontend* workflow).
4. Update the CloudFront **security-headers policy** of the frontend distribution from
   `deploy/cloudfront/frontend-security-headers.json`. The new version allows Razorpay Checkout
   (`checkout.razorpay.com`, `api.razorpay.com`, `lumberjack.razorpay.com`). Without it the payment
   window won't open.
5. As admin, check the plans at `/admin/plans`, then prices and the trial length at
   `/admin/pricing`. It should say **Razorpay keys configured**.
6. Recommended: at `/admin/memberships` → *Complimentary access*, tick **All students and parents**
   and give existing learners a grace period (for example 30 days of Plus). Once sales open, a
   learner without a membership is locked out, so this keeps everyone learning on launch day.
7. Open sales: `/admin/pricing` → **Open sales**, then confirm.

## Step 10 — First real purchase

1. With your own card, buy the cheapest plan with **Pay once**.
2. Check three places:
   - it appears in `/admin/payments` and `/admin/memberships`;
   - the Razorpay Dashboard (**Live**) shows the payment;
   - Webhooks shows `200` deliveries.
3. Refund it from `/admin/payments`.
4. Start a free trial with a real card, confirm the ₹5 check is refunded, then cancel the trial.

If the payment screen says success but nothing is captured, the server still has **test** keys.

---

## Rotating keys

- **API keys:** Dashboard (right mode) → **Account & Settings** → **API Keys** → **Generate new key**.
  1. Confirm with the OTP sent to the registered mobile.
  2. Put the new Key Id and Secret in `/srv/intellia360/shared/.env` and run `pm2 restart intellia360-api`.
  3. Deactivate the old key (Razorpay lets you do it at once or within 24 hours).

  There is only one active key pair per account and mode.
- **Webhook secret:**
  1. In `/srv/intellia360/shared/.env`, move the current value to `RAZORPAY_WEBHOOK_SECRET_PREVIOUS`
     and put the new one in `RAZORPAY_WEBHOOK_SECRET`.
  2. Restart PM2.
  3. Edit the webhook in the Dashboard and enter the new secret.
  4. Razorpay keeps retrying older deliveries signed with the old secret. The API accepts both
     secrets until you delete the `_PREVIOUS` line, a day or two later.

## Troubleshooting

| What you see | Cause | Fix |
|---|---|---|
| "Payments are not set up yet" | `RAZORPAY_KEY_ID` / `RAZORPAY_KEY_SECRET` missing on the API | Add them, restart PM2 |
| "Memberships are not on sale yet" / "Available soon" | Sales are closed | `/admin/pricing` → **Open sales** |
| The admin switch is disabled ("BILLING_ENABLED=false keeps sales closed") | The emergency stop is set on the server | Remove `BILLING_ENABLED=false` from the env file, restart PM2 |
| A learner sees "Start your membership to keep learning" | No trial, paid plan or complimentary access, and sales are open | They start a trial, or give access at `/admin/memberships` |
| "Plans that renew automatically, and the free trial, can't be started yet" (Pay once works) | Subscriptions isn't enabled on the Razorpay account in this mode; `/admin/pricing` → **Check Razorpay** shows ✗ for auto-renew | Step 2, in Live mode; ask Razorpay Support if Subscriptions isn't in the menu |
| "The payment could not be started (Razorpay: …)" | Razorpay refused the request; its reason is in the brackets | Fix what it names; **Check Razorpay** on `/admin/pricing` |
| Payment window doesn't open | Frontend CSP not updated, or an ad blocker | Step 9.4 |
| Webhook deliveries fail with `400 Invalid signature` | Webhook secret differs between Razorpay and the env file | Make them identical, restart |
| Webhook deliveries fail with `503` | `RAZORPAY_WEBHOOK_SECRET` not set | Set it, restart |
| Webhook shows *Disabled* in the Dashboard | It failed for 24 hours | Fix the cause, re-enable it, then *Sync with Razorpay* on `/admin/memberships` |
| Foreign card declined | International cards not activated yet | Step 3 |
| UPI missing from checkout | UPI off in Subscriptions settings, buyer outside India, or charge over ₹15,000 | Step 2; it's card-only abroad by design |
| "Indian banks only auto-renew up to ₹15,000" | A family plan above the mandate limit | Buyer chooses *Pay once*, or lower the price |
| "…already had a free trial or a membership" | The learner already used their one trial | Buy without the trial |
| Success screen, no money received | Test keys in production | Step 7 / 9 |

## Sources (checked November 2026)

- [Razorpay API keys](https://razorpay.com/docs/payments/dashboard/account-settings/api-keys/)
- [Set up webhooks](https://razorpay.com/docs/webhooks/setup-edit-payments/)
- [Subscriptions: create, including free trials](https://razorpay.com/docs/payments/subscriptions/create/)
- [Subscriptions workflow: authentication amount](https://razorpay.com/docs/payments/subscriptions/workflow/)
- [Test Subscriptions: test cards, Charge this now](https://razorpay.com/docs/payments/subscriptions/test/)
- [Subscriptions settings: cards, UPI, eMandate](https://razorpay.com/docs/payments/subscriptions/settings/)
- [International payments](https://razorpay.com/docs/payments/international-payments/)
- [Show only cards in Checkout](https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/configure-payment-methods/sample-code/)

Razorpay changes its Dashboard from time to time. If a menu name differs, use the Dashboard's
search box.
