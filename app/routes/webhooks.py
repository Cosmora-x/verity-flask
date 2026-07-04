"""Stripe webhook endpoint. Idempotent; signature-verified in live mode.
Dev: exercise it with the Stripe CLI (`stripe listen --forward-to
localhost:8000/webhooks/stripe`) or POST a payment_intent.succeeded event by hand.
"""
from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify, request

from ..extensions import db
from ..models import Booking
from ..services import payments
from ..services.booking_flow import confirm_paid_booking

bp = Blueprint("webhooks", __name__, url_prefix="/webhooks")


@bp.post("/stripe")
def stripe_webhook():
    event = payments.verify_webhook(request)
    if event is None:
        return jsonify({"error": "Invalid payload or signature"}), 400

    event_type = event.get("type", "")
    obj = (event.get("data") or {}).get("object") or {}
    pi_id = obj.get("id")

    if event_type == "payment_intent.succeeded" and pi_id:
        booking = Booking.query.filter_by(stripe_payment_intent_id=pi_id).first()
        if not booking:
            # Not ours (or already pruned) — ack so Stripe stops retrying.
            return jsonify({"received": True, "outcome": "unknown_payment_intent"})
        result = confirm_paid_booking(booking)
        return jsonify({"received": True, "outcome": result["outcome"]})

    if event_type == "payment_intent.payment_failed" and pi_id:
        booking = Booking.query.filter_by(stripe_payment_intent_id=pi_id).first()
        if booking and booking.status == "held":
            # Leave the hold in place; the customer can retry until it lapses.
            current_app.logger.info("Payment failed for booking %s", booking.booking_ref)
        return jsonify({"received": True, "outcome": "payment_failed_noted"})

    if event_type == "charge.refunded" and obj.get("payment_intent"):
        booking = Booking.query.filter_by(
            stripe_payment_intent_id=obj["payment_intent"]
        ).first()
        if booking and not booking.refunded_at:
            booking.refunded_at = datetime.now(timezone.utc)
            db.session.commit()
        return jsonify({"received": True, "outcome": "refund_recorded"})

    return jsonify({"received": True, "outcome": "ignored"})
