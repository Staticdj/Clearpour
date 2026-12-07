"""
Offline self-test for the billing/entitlement layer. No Stripe, no network.

Uses a temp SQLite file and a fake 'event' dict to prove:
  * account CRUD (create, get, update)
  * Stripe status -> our status mapping
  * entitlement (trialing/active/comped allowed; past_due/canceled blocked)
  * webhook apply_event for checkout.completed, subscription.updated/deleted,
    payment_failed
  * comp flow
Run: python selftest_billing.py
"""
import os
import tempfile

import store
import billing


def ok(cond, label):
    print(("PASS" if cond else "FAIL"), "-", label)
    assert cond, label


def run():
    tmp = os.path.join(tempfile.mkdtemp(), "t.db")
    store.init(tmp)

    # --- CRUD ---
    a = store.create_account(tmp, "Owner@Pub.com", "Test Pub", venues=3)
    ok(a["email"] == "owner@pub.com", "email lowercased on create")
    ok(a["status"] == "new" and a["venues"] == 3, "new account defaults")
    ok(store.get_by_email(tmp, "OWNER@pub.com")["business"] == "Test Pub", "get_by_email case-insensitive")

    # --- status mapping ---
    ok(billing.map_status("trialing") == "trialing", "map trialing")
    ok(billing.map_status("unpaid") == "past_due", "map unpaid -> past_due")
    ok(billing.map_status("incomplete_expired") == "canceled", "map incomplete_expired -> canceled")

    # --- entitlement ---
    ok(not billing.is_entitled(a), "new account not entitled")
    ok(billing.is_entitled({"status": "trialing", "comped": 0}), "trialing entitled")
    ok(billing.is_entitled({"status": "active", "comped": 0}), "active entitled")
    ok(not billing.is_entitled({"status": "past_due", "comped": 0}), "past_due blocked")
    ok(not billing.is_entitled({"status": "canceled", "comped": 0}), "canceled blocked")
    ok(billing.is_entitled({"status": "canceled", "comped": 1}), "comped always entitled")

    # --- webhook: checkout.session.completed (with expanded subscription) ---
    evt = {"type": "checkout.session.completed", "data": {"object": {
        "client_reference_id": "owner@pub.com", "customer": "cus_1",
        "subscription": {"id": "sub_1", "customer": "cus_1", "status": "trialing", "trial_end": 1799999999}}}}
    billing.apply_event(tmp, evt)
    a = store.get_by_email(tmp, "owner@pub.com")
    ok(a["status"] == "trialing" and a["stripe_sub"] == "sub_1" and a["trial_end"] == 1799999999,
       "checkout.completed -> trialing + ids + trial_end")
    ok(billing.is_entitled(a), "account now entitled (trialing)")

    # --- webhook: subscription.updated -> active ---
    billing.apply_event(tmp, {"type": "customer.subscription.updated", "data": {"object": {
        "id": "sub_1", "customer": "cus_1", "status": "active", "trial_end": 0}}})
    a = store.get_by_email(tmp, "owner@pub.com")
    ok(a["status"] == "active", "subscription.updated -> active")

    # --- webhook: payment_failed -> past_due (found by customer) ---
    billing.apply_event(tmp, {"type": "invoice.payment_failed", "data": {"object": {"customer": "cus_1"}}})
    ok(store.get_by_email(tmp, "owner@pub.com")["status"] == "past_due", "payment_failed -> past_due")
    ok(not billing.is_entitled(store.get_by_email(tmp, "owner@pub.com")), "past_due now blocked")

    # --- webhook: subscription.deleted -> canceled ---
    billing.apply_event(tmp, {"type": "customer.subscription.deleted", "data": {"object": {
        "id": "sub_1", "customer": "cus_1", "status": "canceled"}}})
    ok(store.get_by_email(tmp, "owner@pub.com")["status"] == "canceled", "subscription.deleted -> canceled")

    # --- comp flow ---
    store.mark_comped(tmp, "owner@pub.com")
    a = store.get_by_email(tmp, "owner@pub.com")
    ok(a["comped"] == 1 and billing.is_entitled(a), "comped account entitled despite canceled sub")

    print("\nAll billing self-tests passed.")


if __name__ == "__main__":
    run()
