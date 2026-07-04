"""Shared confirm/cancel logic used by the pay endpoint, the Stripe webhook
and the admin portal — so the webhook race rules (spec 3.6) live in one place."""
from datetime import datetime, timezone

from ..extensions import db
from ..models import Booking, audit
from . import emails, payments
from .availability import live_booking_filter


def confirm_paid_booking(booking):
    """Confirm after payment success. Re-verifies the slot in case the hold
    lapsed before payment landed; auto-refunds if the slot was taken.
    Idempotent: confirming a confirmed booking is a no-op."""
    now = datetime.now(timezone.utc)
    if booking.status == "confirmed":
        return {"outcome": "already_confirmed"}

    if booking.status not in ("held", "expired"):
        return {"outcome": "invalid_state", "status": booking.status}

    hold_lapsed = booking.locked_until is not None and booking.locked_until <= now
    if booking.status == "expired" or hold_lapsed:
        clash = Booking.query.filter(
            Booking.room_id == booking.room_id,
            Booking.id != booking.id,
            Booking.start_at < booking.end_at,
            Booking.end_at > booking.start_at,
            live_booking_filter(now),
        ).first()
        if clash:
            refund = payments.create_refund(booking)
            booking.status = "expired"
            booking.refunded_at = now
            booking.stripe_refund_id = refund["id"]
            db.session.commit()
            emails.booking_cancelled(booking, refunded=True)
            return {"outcome": "slot_taken_refunded"}

    booking.status = "confirmed"
    booking.locked_until = None
    booking.paid_at = now
    db.session.commit()
    emails.booking_confirmed(booking)
    return {"outcome": "confirmed"}


def cancel_booking(booking, actor_user_id=None, note=None):
    """Cancel + full refund of everything paid (charity absorbs Stripe fees)."""
    now = datetime.now(timezone.utc)
    refunded = False
    if booking.paid_at and not booking.refunded_at:
        refund = payments.create_refund(booking)
        booking.refunded_at = now
        booking.stripe_refund_id = refund["id"]
        refunded = True
    booking.status = "cancelled"
    booking.cancelled_at = now
    booking.cancelled_by = actor_user_id
    booking.cancellation_note = note
    audit(
        actor_user_id,
        booking.room.venue_id,
        "booking.cancelled",
        "booking",
        booking.id,
        {"refunded": refunded, "note": note},
    )
    db.session.commit()
    emails.booking_cancelled(booking, refunded=refunded)
    return refunded
