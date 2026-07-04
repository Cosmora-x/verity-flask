import uuid
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy.exc import IntegrityError

from ..auth import auth_required
from ..extensions import db
from ..models import Booking, Room, TermsVersion
from ..services import payments
from ..services.availability import expire_stale_holds, validate_slot
from ..services.booking_flow import cancel_booking, confirm_paid_booking
from ..services.pricing import quote
from ..services.recurring import ensure_materialized

bp = Blueprint("bookings", __name__, url_prefix="/api/bookings")


def _own_booking_or_404(booking_id):
    try:
        bid = uuid.UUID(booking_id)
    except ValueError:
        return None
    booking = Booking.query.get(bid)
    if not booking or booking.user_id != g.user.id:
        return None
    return booking


@bp.post("/hold")
@auth_required
def create_hold():
    """Step 5 (spec 3.1): lock the slot before payment. Concurrency-safe via the
    DB exclusion constraint — a violating insert means the slot was just taken."""
    data = request.get_json() or {}
    try:
        room = Room.query.get(uuid.UUID(data["room_id"]))
        start_at = datetime.fromisoformat(data["start_at"])
        end_at = datetime.fromisoformat(data["end_at"])
    except (KeyError, ValueError):
        return jsonify({"error": "room_id, start_at and end_at are required"}), 400
    if not room or not room.is_active:
        return jsonify({"error": "Room not found"}), 404

    # Make sure open-ended recurring instances exist for this date before we
    # rely on the exclusion constraint to reject clashes.
    ensure_materialized(room, end_at.date())

    err = validate_slot(
        room, start_at, end_at,
        current_app.config["DAY_OPEN_HOUR"], current_app.config["DAY_CLOSE_HOUR"],
    )
    if err:
        return jsonify({"error": err}), 422

    q = quote(room, start_at, end_at)
    if q is None:
        return jsonify({"error": "No rate is set for that day."}), 422

    hold_minutes = current_app.config["HOLD_MINUTES"]
    booking = Booking(
        room_id=room.id,
        user_id=g.user.id,
        source="online",
        status="held",
        start_at=start_at,
        end_at=end_at,
        locked_until=datetime.now(timezone.utc) + timedelta(minutes=hold_minutes),
        contact_name=g.user.full_name,
        contact_email=g.user.email,
        contact_phone=g.user.phone,
        hourly_rate_pence=q["hourly_rate_pence"],
        total_pence=q["total_pence"],
    )
    try:
        expire_stale_holds(room.id)
        db.session.add(booking)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"error": "Sorry, that slot has just been taken."}), 409

    return jsonify({"booking": booking.to_dict(), "hold_minutes": hold_minutes}), 201


@bp.put("/<booking_id>/details")
@auth_required
def update_details(booking_id):
    """Steps 6-7 (spec 3.1): event details + individual agreement declarations."""
    booking = _own_booking_or_404(booking_id)
    if not booking:
        return jsonify({"error": "Booking not found"}), 404
    if booking.status != "held":
        return jsonify({"error": "This booking can no longer be edited."}), 409

    data = request.get_json() or {}
    now = datetime.now(timezone.utc)

    booking.event_description = data.get("event_description")
    booking.contact_phone = data.get("contact_phone") or booking.contact_phone
    booking.alcohol_present = bool(data.get("alcohol_present"))
    booking.alcohol_sold = booking.alcohol_present and bool(data.get("alcohol_sold"))

    if booking.alcohol_sold:
        if not data.get("ten_declared"):
            return jsonify({
                "error": "You must confirm you will obtain a Temporary Event Notice "
                         "(TEN) before alcohol can be sold or supplied."
            }), 422
        if not data.get("ten_applicant_name") or not data.get("ten_applicant_phone"):
            return jsonify({"error": "TEN applicant name and phone are required."}), 422
        booking.ten_declared_at = now
        booking.ten_applicant_name = data["ten_applicant_name"]
        booking.ten_applicant_phone = data["ten_applicant_phone"]
    else:
        booking.ten_declared_at = None
        booking.ten_applicant_name = None
        booking.ten_applicant_phone = None

    agreements = data.get("agreements") or {}
    required = ["terms", "helium_balloons", "over_18_responsibility", "vacate_on_time"]
    if not all(agreements.get(k) for k in required):
        return jsonify({"error": "All declarations must be accepted individually."}), 422

    terms = (
        TermsVersion.query.filter_by(venue_id=booking.room.venue_id)
        .order_by(TermsVersion.version.desc())
        .first()
    )
    booking.terms_version_id = terms.id if terms else None
    booking.terms_accepted_at = now
    db.session.commit()
    return jsonify({"booking": booking.to_dict()})


@bp.post("/<booking_id>/payment-intent")
@auth_required
def payment_intent(booking_id):
    """Step 8: create the (stubbed) Stripe Payment Intent for this hold."""
    booking = _own_booking_or_404(booking_id)
    if not booking:
        return jsonify({"error": "Booking not found"}), 404
    if booking.status != "held":
        return jsonify({"error": "This booking is not awaiting payment."}), 409
    if booking.terms_accepted_at is None:
        return jsonify({"error": "Please accept the declarations first."}), 422

    pi = payments.create_payment_intent(booking, g.user)
    booking.stripe_payment_intent_id = pi["id"]
    db.session.commit()
    return jsonify({
        "payment_intent_id": pi["id"],
        "client_secret": pi["client_secret"],
        "amount": pi["amount"],
        "mode": current_app.config["PAYMENTS_MODE"],
    })


@bp.post("/<booking_id>/pay")
@auth_required
def pay(booking_id):
    """Dev-mode payment: simulates the card payment succeeding and runs exactly
    the same confirmation path the Stripe webhook uses."""
    booking = _own_booking_or_404(booking_id)
    if not booking:
        return jsonify({"error": "Booking not found"}), 404
    if not booking.stripe_payment_intent_id:
        return jsonify({"error": "Create a payment intent first."}), 422

    payments.confirm_payment_intent(booking.stripe_payment_intent_id)
    result = confirm_paid_booking(booking)
    if result["outcome"] == "slot_taken_refunded":
        return jsonify({
            "error": "Your hold expired and the slot was taken. Your payment has been refunded in full.",
            "outcome": result["outcome"],
        }), 409
    if result["outcome"] == "invalid_state":
        return jsonify({"error": "This booking cannot be paid.", "outcome": result["outcome"]}), 409
    return jsonify({"booking": booking.to_dict(), "outcome": result["outcome"]})


@bp.post("/<booking_id>/release")
@auth_required
def release(booking_id):
    """User backed out of checkout — free the slot immediately."""
    booking = _own_booking_or_404(booking_id)
    if not booking:
        return jsonify({"error": "Booking not found"}), 404
    if booking.status == "held":
        booking.status = "expired"
        db.session.commit()
    return jsonify({"booking": booking.to_dict()})


@bp.get("/mine")
@auth_required
def my_bookings():
    bookings = (
        Booking.query.filter(Booking.user_id == g.user.id, Booking.status != "expired")
        .order_by(Booking.start_at.desc())
        .all()
    )
    return jsonify({"bookings": [b.to_dict() for b in bookings]})


@bp.get("/<booking_id>")
@auth_required
def get_booking(booking_id):
    booking = _own_booking_or_404(booking_id)
    if not booking:
        return jsonify({"error": "Booking not found"}), 404
    d = booking.to_dict()
    d["venue"] = booking.room.venue.to_dict()
    return jsonify({"booking": d})


@bp.post("/<booking_id>/cancel")
@auth_required
def cancel(booking_id):
    """Self-serve cancellation: >= 48h before start, always a full refund."""
    booking = _own_booking_or_404(booking_id)
    if not booking:
        return jsonify({"error": "Booking not found"}), 404
    if booking.status != "confirmed":
        return jsonify({"error": "Only confirmed bookings can be cancelled."}), 409

    hours_until = (booking.start_at - datetime.now(timezone.utc)).total_seconds() / 3600
    if hours_until < current_app.config["SELF_CANCEL_MIN_HOURS"]:
        venue = booking.room.venue
        return jsonify({
            "error": f"Within 48 hours of your hire, please phone {venue.manager_name} "
                     f"on {venue.manager_phone} to cancel."
        }), 422

    refunded = cancel_booking(booking, actor_user_id=g.user.id, note="Self-serve cancellation")
    return jsonify({"booking": booking.to_dict(), "refunded": refunded})
