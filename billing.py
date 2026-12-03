"""
Stripe billing for Clearpour - subscriptions with a free trial, via Stripe Checkout.

Why Checkout: it's Stripe's hosted page, so Clearpour never touches card numbers.
We create a subscription-mode Checkout session with a trial, send the customer to
Stripe, and a webhook tells us when they're trialing / active / past due / gone.

Flow:
  1. signup -> create_checkout_session() -> redirect customer to Stripe
  2. customer enters card, trial starts (no charge until trial_end)
  3. Stripe -> webhook -> apply_event() updates the account's status
  4. entitlement gate uses is_entitled() to allow or block app access

Comped accounts (Golden Crown, internal) skip Stripe entirely: status 'comped',
always entitled.

Everything that talks to Stripe is guarded; the pure logic (status mapping,
entitlement, applying a parsed event) is import-safe and unit-tested offline.
"""
import time

try:
    import stripe
except Exception:                      # pragma: no cover
    stripe = None

import store

# subscription states that grant access
ENTITLED = {"trialing", "active", "comped"}

# Stripe subscription.status  ->  our account.status
_STATUS_MAP = {
    "trialing": "trialing",
    "active": "active",
    "past_due": "past_due",
    "unpaid": "past_due",
    "canceled": "canceled",
    "incomplete": "incomplete",
    "incomplete_expired": "canceled",
    "paused": "paused",
}


def map_status(stripe_status):
    return _STATUS_MAP.get(stripe_status, stripe_status or "unknown")


def is_entitled(account):
    """True if this account may use the app."""
    if not account:
        return False
    if account.get("comped"):
        return True
    return account.get("status") in ENTITLED


def configure(cfg):
    """Set the Stripe secret key from config. Returns True if Stripe is usable."""
    b = cfg.get("billing", {})
    key = b.get("secretKey")
    if stripe and key:
        stripe.api_key = key
        return True
    return False


# ---------------------------------------------------------------------------
# Stripe calls (guarded)
# ---------------------------------------------------------------------------
def create_checkout_session(cfg, email, venues):
    """Create a trial subscription Checkout session; return its URL (or None)."""
    b = cfg.get("billing", {})
    if not (stripe and b.get("secretKey") and b.get("priceId")):
        return None
    base = (cfg.get("appBaseUrl") or "").rstrip("/")
    sess = stripe.checkout.Session.create(
        mode="subscription",
        customer_email=email,
        client_reference_id=email,
        line_items=[{"price": b["priceId"], "quantity": max(1, int(venues or 1))}],
        subscription_data={"trial_period_days": int(b.get("trialDays", 14))},
        allow_promotion_codes=True,
        success_url=base + "/billing/return?session_id={CHECKOUT_SESSION_ID}",
        cancel_url=base + "/signup?canceled=1",
    )
    return sess.url


def retrieve_checkout(session_id):
    """Fetch a completed Checkout session (expanded) to confirm + log the user in."""
    if not stripe:
        return None
    return stripe.checkout.Session.retrieve(session_id, expand=["subscription"])


def parse_webhook(payload, sig_header, signing_secret):
    """Verify the Stripe signature and return the event dict. Raises on bad signature."""
    if not stripe:
        raise RuntimeError("stripe library not available")
    return stripe.Webhook.construct_event(payload, sig_header, signing_secret)


# ---------------------------------------------------------------------------
# Pure: apply a (already-parsed) event to the store
# ---------------------------------------------------------------------------
def _sub_fields(sub):
    """Pull the bits we store from a subscription object/dict."""
    get = sub.get if isinstance(sub, dict) else (lambda k, d=None: getattr(sub, k, d))
    return {"status": map_status(get("status")),
            "stripe_sub": get("id"),
            "stripe_customer": get("customer"),
            "trial_end": int(get("trial_end") or 0)}


def apply_event(store_path, event):
    """Update the matching account from a Stripe event dict. Returns the email touched, or None."""
    etype = event.get("type")
    obj = (event.get("data") or {}).get("object") or {}

    if etype == "checkout.session.completed":
        email = (obj.get("client_reference_id") or obj.get("customer_email") or "").lower()
        if not email:
            return None
        fields = {"status": "trialing",
                  "stripe_customer": obj.get("customer"),
                  "stripe_sub": obj.get("subscription")}
        # if the subscription was expanded, take its real status/trial_end
        sub = obj.get("subscription")
        if isinstance(sub, dict):
            fields.update(_sub_fields(sub))
        store.update(store_path, email, **{k: v for k, v in fields.items() if v is not None})
        return email

    if etype in ("customer.subscription.updated", "customer.subscription.created",
                 "customer.subscription.deleted"):
        acct = (store.get_by_subscription(store_path, obj.get("id"))
                or store.get_by_customer(store_path, obj.get("customer")))
        if not acct:
            return None
        fields = _sub_fields(obj)
        if etype == "customer.subscription.deleted":
            fields["status"] = "canceled"
        store.update(store_path, acct["email"], **fields)
        return acct["email"]

    if etype == "invoice.payment_failed":
        acct = store.get_by_customer(store_path, obj.get("customer"))
        if acct and not acct.get("comped"):
            store.update(store_path, acct["email"], status="past_due")
            return acct["email"]

    return None
