/**
 * Shapes of the billing API (apps/backend/src/app/api/billing, /api/admin/billing,
 * /api/student/membership), shared with the frontend.
 */
import type {
  BillingInterval,
  BillingMode,
  BillingProduct,
  MembershipTier,
  PlanConfig,
  PlanTier,
  TierLimits,
} from "../../billing/plans";

export type SubscriptionStatus =
  | "CREATED"
  | "AUTHENTICATED"
  | "ACTIVE"
  | "PENDING"
  | "HALTED"
  | "PAUSED"
  | "CANCELLED"
  | "COMPLETED"
  | "EXPIRED"
  | "REFUNDED";

/** One price in the catalog: the price of ONE learner for one period. */
export interface CatalogPrice {
  priceId: string;
  product: BillingProduct;
  tier: PlanTier;
  interval: BillingInterval;
  currency: string;
  amountMinor: number;
}

/** GET /api/billing/catalog */
export interface BillingCatalog {
  /** Sales are open (an administrator's switch). */
  billingEnabled: boolean;
  /** The country the buyer chose; null until they choose one (no prices then). */
  country: string | null;
  /** Currency the prices below are in; null when no country is chosen or it cannot be served. */
  currency: string | null;
  /** The plans on sale, in display order, as administrators configured them. */
  plans: PlanConfig[];
  allowedCurrencies: string[];
  /** Every currency the price book has prices in. */
  pricedCurrencies: string[];
  familyDiscountPercent: number;
  maxSeats: number;
  /** Free-trial days for memberships (0: no trial). */
  trialDays: number;
  /** Buyers in this country must pay by card (everywhere except India). */
  cardRequired: boolean;
  prices: CatalogPrice[];
}

/** What one learner can use right now. GET /api/student/membership */
export interface MembershipAccess {
  billingEnabled: boolean;
  /**
   * May use the student portal: has a membership (trial, paid or given by an
   * administrator), is an administrator, or sales are closed.
   */
  hasMembership: boolean;
  tier: MembershipTier;
  intelliaPlay: boolean;
  limits: TierLimits;
  membershipEndsAt: string | null;
  intelliaPlayEndsAt: string | null;
  aiTutorUsedToday: number;
}

export interface BillingLearner {
  id: string;
  name: string;
  /** The signed-in account itself. */
  self: boolean;
  membershipTier: MembershipTier;
  intelliaPlay: boolean;
  /** Has never had a membership trial or paid membership, so can start a trial. */
  trialEligible: boolean;
}

export interface BillingSubscriptionView {
  id: string;
  product: BillingProduct;
  tier: PlanTier;
  interval: BillingInterval;
  mode: BillingMode;
  currency: string;
  seats: number;
  amountMinor: number;
  status: SubscriptionStatus;
  learners: { id: string; name: string }[];
  currentPeriodEnd: string | null;
  cancelAtPeriodEnd: boolean;
  graceUntil: string | null;
  /** When billing starts after a free trial (null: no trial). */
  trialEndsAt: string | null;
  /** In a free trial right now (not yet charged). */
  inTrial: boolean;
  pendingChange: { tier: PlanTier; seats: number; amountMinor: number; learnerIds: string[] } | null;
  /** True while this purchase gives its learners access. */
  grantsAccess: boolean;
  canCancel: boolean;
  canChange: boolean;
  createdAt: string;
}

export interface BillingPaymentView {
  id: string;
  transactionId: string;
  amountMinor: number;
  currency: string;
  status: string;
  description: string;
  date: string;
}

/** GET /api/billing/me */
export interface BillingOverview {
  billingEnabled: boolean;
  /** False until Razorpay keys are configured on the API. */
  gatewayConfigured: boolean;
  profile: { country: string; currency: string } | null;
  learners: BillingLearner[];
  subscriptions: BillingSubscriptionView[];
  payments: BillingPaymentView[];
}

/** POST /api/billing/checkout */
export interface CheckoutRequest {
  product: BillingProduct;
  tier: PlanTier;
  interval: BillingInterval;
  mode: BillingMode;
  learnerIds: string[];
  country: string;
  currency: string;
  /** Start with the free trial (memberships, auto-renew, eligible learners only). */
  trial?: boolean;
  /**
   * The grade each learner studies in, by learner id ("grade7"), as the buyer
   * chose it at checkout. Saved to each learner's profile. The current page
   * always sends one per learner; the API accepts its absence from older pages.
   */
  grades?: Record<string, string>;
}

export interface CheckoutSession {
  recordId: string;
  kind: "subscription" | "order";
  keyId: string;
  subscriptionId?: string;
  orderId?: string;
  amountMinor: number;
  currency: string;
  name: string;
  description: string;
  prefill: { name: string; email: string };
  /** Set when this checkout starts a free trial: the first charge is on this date. */
  trialEndsAt: string | null;
  /** Show only card payment in Checkout (buyers outside India). */
  cardOnly: boolean;
}

/** POST /api/billing/verify — the fields Razorpay Checkout hands its success handler. */
export interface VerifyCheckoutRequest {
  recordId: string;
  razorpay_payment_id: string;
  razorpay_signature: string;
  razorpay_subscription_id?: string;
  razorpay_order_id?: string;
}

/** POST /api/billing/family/code */
export interface FamilyLinkCode {
  code: string;
  expiresAt: string;
}

// ─── Admin ────────────────────────────────────────────────────────────────────

export interface AdminPriceRow {
  id: string;
  product: BillingProduct;
  tier: PlanTier;
  interval: BillingInterval;
  currency: string;
  amountMinor: number;
  version: number;
  createdAt: string;
  createdBy: string | null;
}

/** GET /api/admin/billing/prices */
export interface AdminPriceBook {
  prices: AdminPriceRow[];
  familyDiscountPercent: number;
  trialDays: number;
  gatewayConfigured: boolean;
  /** Sales are open right now. */
  billingEnabled: boolean;
  /** The administrators' switch: true/false, or null when never set (follows the server default). */
  salesSwitch: boolean | null;
  /** BILLING_ENABLED=false on the server forces sales off, whatever the switch says. */
  serverLocked: boolean;
}

/** GET /api/admin/billing/razorpay: what Razorpay says about the keys, read-only. */
export interface AdminRazorpayCheck {
  /** From the key id: rzp_live_… or rzp_test_…; null without keys. */
  mode: "live" | "test" | null;
  /** One-time payments (Razorpay Orders): proves the keys work. */
  payments: { ok: boolean; message: string };
  /** Auto-renew and the free trial (Razorpay Subscriptions, enabled per account and mode). */
  subscriptions: { ok: boolean; message: string };
}

/** GET /api/admin/billing/plans */
export interface AdminPlanRow extends PlanConfig {
  updatedAt: string | null;
  updatedBy: string | null;
}

export interface AdminSubscriptionRow extends BillingSubscriptionView {
  payer: { id: string; name: string; email: string };
  gatewayId: string;
}

export interface AdminGrantRow {
  id: string;
  user: { id: string; name: string; email: string };
  product: BillingProduct;
  tier: PlanTier;
  validUntil: string;
  reason: string | null;
  grantedBy: string;
  revokedAt: string | null;
  createdAt: string;
}
