"""Stripe integration behind a dev stub.

PAYMENTS_MODE=stub (dev): payment intents are fabricated locally and always
succeed; refunds always succeed. All the hooks are in place — the booking flow,
webhook endpoint and refund path are identical to live mode — so switching to
real Stripe is a matter of implementing the three functions below with the
stripe SDK and setting PAYMENTS_MODE=live.
"""
import secrets

from flask import current_app


def _stub_id(prefix):
    return f"{prefix}_dev_{secrets.token_hex(12)}"


def create_payment_intent(booking, user):
    if current_app.config["PAYMENTS_MODE"] == "stub":
        pi_id = _stub_id("pi")
        return {
            "id": pi_id,
            "client_secret": f"{pi_id}_secret_{secrets.token_hex(8)}",
            "amount": booking.total_pence,
            "currency": "gbp",
            "status": "requires_payment_method",
        }
    raise NotImplementedError(
        "Live Stripe not wired yet: use stripe.PaymentIntent.create(amount=..., "
        "currency='gbp', customer=..., metadata={'booking_id': ...})"
    )


def confirm_payment_intent(payment_intent_id):
    """Dev stub: confirming always succeeds. In live mode confirmation happens
    client-side via Stripe Elements and lands on the webhook instead."""
    if current_app.config["PAYMENTS_MODE"] == "stub":
        return {"id": payment_intent_id, "status": "succeeded"}
    raise NotImplementedError("Live mode confirms via Stripe Elements + webhook")


def create_refund(booking):
    if current_app.config["PAYMENTS_MODE"] == "stub":
        return {"id": _stub_id("re"), "status": "succeeded"}
    raise NotImplementedError(
        "Live: stripe.Refund.create(payment_intent=booking.stripe_payment_intent_id)"
    )


def verify_webhook(request):
    """Return the event dict, or None if the signature is invalid.
    Stub mode trusts the payload; live mode must verify STRIPE_WEBHOOK_SECRET."""
    if current_app.config["PAYMENTS_MODE"] == "stub":
        return request.get_json(silent=True)
    raise NotImplementedError(
        "Live: stripe.Webhook.construct_event(request.data, "
        "request.headers['Stripe-Signature'], STRIPE_WEBHOOK_SECRET)"
    )
