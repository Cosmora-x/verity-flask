import csv
import io
import uuid
from datetime import date, datetime, time, timezone

from flask import Blueprint, Response, current_app, g, jsonify, request
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from ..auth import admin_required, require_venue_access
from ..extensions import db
from ..models import (
    Blackout, Booking, RateCard, RecurringSeries, Room, TermsVersion, Venue, audit,
)
from ..services.availability import expire_stale_holds, validate_slot
from ..services.booking_flow import cancel_booking
from ..services.pricing import quote
from ..services.recurring import ensure_materialized, generate_instances, horizon_for

bp = Blueprint("admin", __name__, url_prefix="/api/admin")


def _venue_from_request():
    """Resolve + authorise the venue for this admin request. Returns (venue, error)."""
    venue_id = request.args.get("venue_id") or (request.get_json(silent=True) or {}).get("venue_id")
    if not venue_id:
        return None, (jsonify({"error": "venue_id is required"}), 400)
    try:
        venue = Venue.query.get(uuid.UUID(venue_id))
    except ValueError:
        venue = None
    if not venue:
        return None, (jsonify({"error": "Venue not found"}), 404)
    err = require_venue_access(venue.id)
    if err:
        return None, err
    return venue, None


@bp.get("/venues")
@admin_required
def my_venues():
    """Venues the current admin can manage."""
    venues = []
    for m in g.user.memberships:
        if m.role == "org_admin":
            venues.extend(Venue.query.filter_by(organisation_id=m.organisation_id).all())
        elif m.venue_id:
            v = Venue.query.get(m.venue_id)
            if v:
                venues.append(v)
    seen, out = set(), []
    for v in venues:
        if v.id not in seen:
            seen.add(v.id)
            out.append(v.to_dict(include_rooms=True, admin=True))
    return jsonify({"venues": out})


@bp.get("/dashboard")
@admin_required
def dashboard():
    venue, err = _venue_from_request()
    if err:
        return err
    now = datetime.now(timezone.utc)
    room_ids = [r.id for r in venue.rooms]

    upcoming = (
        Booking.query.filter(
            Booking.room_id.in_(room_ids),
            Booking.status == "confirmed",
            Booking.start_at >= now,
        )
        .order_by(Booking.start_at)
        .limit(10)
        .all()
    )
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    revenue = (
        db.session.query(func.coalesce(func.sum(Booking.total_pence), 0))
        .filter(
            Booking.room_id.in_(room_ids),
            Booking.paid_at >= month_start,
            Booking.refunded_at.is_(None),
        )
        .scalar()
    )
    counts = dict(
        db.session.query(Booking.status, func.count())
        .filter(Booking.room_id.in_(room_ids), Booking.start_at >= now)
        .group_by(Booking.status)
        .all()
    )
    live_holds = (
        Booking.query.filter(
            Booking.room_id.in_(room_ids),
            Booking.status == "held",
            Booking.locked_until > now,
        ).count()
    )
    return jsonify({
        "upcoming": [b.to_dict(admin=True) for b in upcoming],
        "revenue_this_month_pence": int(revenue),
        "upcoming_counts": counts,
        "live_holds": live_holds,
    })


@bp.get("/bookings")
@admin_required
def list_bookings():
    venue, err = _venue_from_request()
    if err:
        return err
    room_ids = [r.id for r in venue.rooms]
    q = Booking.query.filter(Booking.room_id.in_(room_ids))

    if request.args.get("from"):
        q = q.filter(Booking.end_at >= datetime.fromisoformat(request.args["from"]))
    if request.args.get("to"):
        to_dt = datetime.fromisoformat(request.args["to"])
        # Admins can browse past the public horizon — top up open-ended series first.
        for room in venue.rooms:
            ensure_materialized(room, to_dt.date())
        q = q.filter(Booking.start_at <= to_dt)
    status = request.args.get("status")
    if status:
        q = q.filter(Booking.status == status)
    else:
        q = q.filter(Booking.status.in_(["held", "confirmed", "completed", "cancelled"]))
    bookings = q.order_by(Booking.start_at.desc()).limit(500).all()
    return jsonify({"bookings": [b.to_dict(admin=True) for b in bookings]})


@bp.post("/bookings")
@admin_required
def create_manual_booking():
    """Manual booking (phone/historic). Created directly as confirmed, no payment."""
    venue, err = _venue_from_request()
    if err:
        return err
    data = request.get_json() or {}
    try:
        room = Room.query.get(uuid.UUID(data["room_id"]))
        start_at = datetime.fromisoformat(data["start_at"])
        end_at = datetime.fromisoformat(data["end_at"])
    except (KeyError, ValueError):
        return jsonify({"error": "room_id, start_at, end_at are required"}), 400
    if not room or room.venue_id != venue.id:
        return jsonify({"error": "Room not found in this venue"}), 404
    if not data.get("contact_name"):
        return jsonify({"error": "contact_name is required"}), 400

    err_msg = validate_slot(
        room, start_at, end_at,
        current_app.config["DAY_OPEN_HOUR"], current_app.config["DAY_CLOSE_HOUR"],
        skip_lead_time=True,  # admins can backfill historic/phone bookings
    )
    if err_msg:
        return jsonify({"error": err_msg}), 422

    q = quote(room, start_at, end_at)
    booking = Booking(
        room_id=room.id,
        source="manual",
        status="confirmed",
        start_at=start_at,
        end_at=end_at,
        contact_name=data["contact_name"],
        contact_email=data.get("contact_email"),
        contact_phone=data.get("contact_phone"),
        event_description=data.get("event_description"),
        hourly_rate_pence=q["hourly_rate_pence"] if q else None,
        total_pence=data.get("total_pence", q["total_pence"] if q else None),
        paid_at=datetime.now(timezone.utc) if data.get("mark_paid") else None,
    )
    try:
        expire_stale_holds(room.id)
        db.session.add(booking)
        audit(g.user.id, venue.id, "booking.manual_created", "booking", booking.id)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"error": "That slot overlaps an existing booking."}), 409
    return jsonify({"booking": booking.to_dict(admin=True)}), 201


@bp.post("/bookings/<booking_id>/cancel")
@admin_required
def admin_cancel(booking_id):
    try:
        booking = Booking.query.get(uuid.UUID(booking_id))
    except ValueError:
        booking = None
    if not booking:
        return jsonify({"error": "Booking not found"}), 404
    err = require_venue_access(booking.room.venue_id)
    if err:
        return err
    if booking.status not in ("confirmed", "held"):
        return jsonify({"error": "Only confirmed or held bookings can be cancelled."}), 409
    refunded = cancel_booking(
        booking, actor_user_id=g.user.id,
        note=(request.get_json(silent=True) or {}).get("note", "Cancelled by admin"),
    )
    return jsonify({"booking": booking.to_dict(admin=True), "refunded": refunded})


@bp.post("/bookings/<booking_id>/mark-paid")
@admin_required
def mark_paid(booking_id):
    try:
        booking = Booking.query.get(uuid.UUID(booking_id))
    except ValueError:
        booking = None
    if not booking:
        return jsonify({"error": "Booking not found"}), 404
    err = require_venue_access(booking.room.venue_id)
    if err:
        return err
    if booking.source == "online":
        return jsonify({"error": "Online bookings are paid via Stripe."}), 409
    booking.paid_at = datetime.now(timezone.utc)
    data = request.get_json(silent=True) or {}
    if data.get("total_pence") is not None:
        booking.total_pence = int(data["total_pence"])
    audit(g.user.id, booking.room.venue_id, "booking.marked_paid", "booking", booking.id)
    db.session.commit()
    return jsonify({"booking": booking.to_dict(admin=True)})


# ── Recurring bookings ─────────────────────────────────────────────


@bp.post("/recurring")
@admin_required
def create_recurring():
    """Weekly recurring series (e.g. preschool Mon-Fri 08:30-13:00), billed
    off-platform. Omit ends_on for an open-ended series: instances are only
    materialised out to the public booking horizon and topped up lazily as
    people browse later dates, so rows stay bounded. Local times are converted
    per-date so BST is handled."""
    venue, err = _venue_from_request()
    if err:
        return err
    data = request.get_json() or {}
    try:
        room = Room.query.get(uuid.UUID(data["room_id"]))
        starts_on = date.fromisoformat(data["starts_on"])
        ends_on = date.fromisoformat(data["ends_on"]) if data.get("ends_on") else None
        start_t = time.fromisoformat(data["start_time"])  # "08:30"
        end_t = time.fromisoformat(data["end_time"])
        weekdays = sorted({int(w) for w in data["weekdays"]})  # 0=Mon .. 6=Sun
        name = data["name"].strip()
    except (KeyError, ValueError):
        return jsonify({
            "error": "room_id, name, starts_on, start_time, end_time, weekdays required"
        }), 400
    if not room or room.venue_id != venue.id:
        return jsonify({"error": "Room not found in this venue"}), 404
    if end_t <= start_t:
        return jsonify({"error": "end_time must be after start_time"}), 422
    if not weekdays or any(w < 0 or w > 6 for w in weekdays):
        return jsonify({"error": "weekdays must be 0 (Mon) to 6 (Sun)."}), 422
    if ends_on is not None and (
        ends_on < starts_on or (ends_on - starts_on).days > 730
    ):
        return jsonify({"error": "A fixed-end series must run forwards and span at most 2 years."}), 422

    exclusions = {date.fromisoformat(d) for d in data.get("exclusion_dates", [])}
    byday = ",".join(["MO", "TU", "WE", "TH", "FR", "SA", "SU"][w] for w in weekdays)
    rrule_text = f"FREQ=WEEKLY;BYDAY={byday}"
    if ends_on:
        rrule_text += f";UNTIL={ends_on.strftime('%Y%m%d')}"

    gen_until = ends_on or horizon_for(room)
    series = RecurringSeries(
        room_id=room.id, name=name, rrule=rrule_text,
        starts_on=starts_on, ends_on=ends_on,
        start_time=start_t, end_time=end_t, weekdays=weekdays,
        materialized_until=gen_until,
        notes=data.get("notes"), created_by=g.user.id,
    )
    db.session.add(series)
    db.session.flush()

    created, skipped = generate_instances(series, room, starts_on, gen_until, exclusions)
    audit(g.user.id, venue.id, "recurring.created", "recurring_series", series.id,
          {"created": created, "skipped": skipped, "open_ended": ends_on is None})
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"error": "A slot was taken while creating the series — please retry."}), 409
    return jsonify({"series": series.to_dict(), "created": created, "skipped": skipped}), 201


@bp.get("/recurring")
@admin_required
def list_recurring():
    venue, err = _venue_from_request()
    if err:
        return err
    room_ids = [r.id for r in venue.rooms]
    series = RecurringSeries.query.filter(RecurringSeries.room_id.in_(room_ids)).all()
    return jsonify({"series": [s.to_dict() for s in series]})


@bp.delete("/recurring/<series_id>")
@admin_required
def delete_recurring(series_id):
    """End a series: cancels all its future instances. For an open-ended
    series, ends_on is also stamped so the lazy materialiser stops
    generating new instances."""
    try:
        series = RecurringSeries.query.get(uuid.UUID(series_id))
    except ValueError:
        series = None
    if not series:
        return jsonify({"error": "Series not found"}), 404
    room = Room.query.get(series.room_id)
    err = require_venue_access(room.venue_id)
    if err:
        return err
    now = datetime.now(timezone.utc)
    cancelled = (
        Booking.query.filter(
            Booking.recurring_series_id == series.id,
            Booking.status == "confirmed",
            Booking.start_at >= now,
        ).update({"status": "cancelled", "cancelled_at": now, "cancelled_by": g.user.id})
    )
    if series.ends_on is None:
        series.ends_on = date.today()
    audit(g.user.id, room.venue_id, "recurring.cancelled", "recurring_series", series.id,
          {"instances_cancelled": cancelled})
    db.session.commit()
    return jsonify({"cancelled_instances": cancelled})


# ── Pricing ────────────────────────────────────────────────────────


@bp.get("/rate-cards")
@admin_required
def list_rate_cards():
    venue, err = _venue_from_request()
    if err:
        return err
    room_ids = [r.id for r in venue.rooms]
    cards = (
        RateCard.query.filter(RateCard.room_id.in_(room_ids))
        .order_by(RateCard.room_id, RateCard.day_of_week, RateCard.effective_from.desc())
        .all()
    )
    return jsonify({"rate_cards": [c.to_dict() for c in cards]})


@bp.post("/rate-cards")
@admin_required
def set_rates():
    """Effective-dated rates: {room_id, effective_from, rates: {"0": pence, ...}}.
    Existing bookings keep their snapshotted price."""
    venue, err = _venue_from_request()
    if err:
        return err
    data = request.get_json() or {}
    try:
        room = Room.query.get(uuid.UUID(data["room_id"]))
        effective_from = date.fromisoformat(data["effective_from"])
        rates = {int(k): int(v) for k, v in data["rates"].items()}
    except (KeyError, ValueError, AttributeError):
        return jsonify({"error": "room_id, effective_from and rates{dow: pence} required"}), 400
    if not room or room.venue_id != venue.id:
        return jsonify({"error": "Room not found in this venue"}), 404
    if any(dow < 0 or dow > 6 for dow in rates) or any(p < 0 for p in rates.values()):
        return jsonify({"error": "Days must be 0-6 and rates non-negative."}), 422

    for dow, pence in rates.items():
        existing = RateCard.query.filter_by(
            room_id=room.id, day_of_week=dow, effective_from=effective_from
        ).first()
        if existing:
            existing.hourly_rate_pence = pence
        else:
            db.session.add(RateCard(
                room_id=room.id, day_of_week=dow,
                hourly_rate_pence=pence, effective_from=effective_from,
            ))
    audit(g.user.id, venue.id, "rate.changed", "room", room.id,
          {"effective_from": effective_from.isoformat(), "rates": {str(k): v for k, v in rates.items()}})
    db.session.commit()
    return jsonify({"ok": True}), 201


# ── Blackouts ──────────────────────────────────────────────────────


@bp.get("/blackouts")
@admin_required
def list_blackouts():
    venue, err = _venue_from_request()
    if err:
        return err
    blackouts = (
        Blackout.query.filter(Blackout.venue_id == venue.id)
        .order_by(Blackout.start_at.desc())
        .all()
    )
    return jsonify({"blackouts": [b.to_dict() for b in blackouts]})


@bp.post("/blackouts")
@admin_required
def create_blackout():
    venue, err = _venue_from_request()
    if err:
        return err
    data = request.get_json() or {}
    try:
        start_at = datetime.fromisoformat(data["start_at"])
        end_at = datetime.fromisoformat(data["end_at"])
        reason = data["reason"].strip()
    except (KeyError, ValueError):
        return jsonify({"error": "start_at, end_at and reason are required"}), 400
    if end_at <= start_at or not reason:
        return jsonify({"error": "End must be after start and a reason is required."}), 422
    room_id = None
    if data.get("room_id"):
        room = Room.query.get(uuid.UUID(data["room_id"]))
        if not room or room.venue_id != venue.id:
            return jsonify({"error": "Room not found in this venue"}), 404
        room_id = room.id
    blackout = Blackout(
        venue_id=venue.id, room_id=room_id,
        start_at=start_at, end_at=end_at, reason=reason, created_by=g.user.id,
    )
    db.session.add(blackout)
    audit(g.user.id, venue.id, "blackout.created", "blackout", blackout.id, {"reason": reason})
    db.session.commit()
    return jsonify({"blackout": blackout.to_dict()}), 201


@bp.delete("/blackouts/<blackout_id>")
@admin_required
def delete_blackout(blackout_id):
    try:
        blackout = Blackout.query.get(uuid.UUID(blackout_id))
    except ValueError:
        blackout = None
    if not blackout:
        return jsonify({"error": "Blackout not found"}), 404
    err = require_venue_access(blackout.venue_id)
    if err:
        return err
    audit(g.user.id, blackout.venue_id, "blackout.deleted", "blackout", blackout.id)
    db.session.delete(blackout)
    db.session.commit()
    return jsonify({"ok": True})


# ── Venue settings ─────────────────────────────────────────────────


@bp.put("/venues/<venue_id>")
@admin_required
def update_venue(venue_id):
    try:
        venue = Venue.query.get(uuid.UUID(venue_id))
    except ValueError:
        venue = None
    if not venue:
        return jsonify({"error": "Venue not found"}), 404
    err = require_venue_access(venue.id)
    if err:
        return err
    data = request.get_json() or {}
    for field in ("name", "address", "postcode", "what3words", "manager_name",
                  "manager_phone", "access_instructions"):
        if field in data:
            setattr(venue, field, data[field])
    if "notification_emails" in data:
        venue.notification_emails = [e for e in data["notification_emails"] if e]
    audit(g.user.id, venue.id, "venue.updated", "venue", venue.id)
    db.session.commit()
    return jsonify({"venue": venue.to_dict(include_rooms=True, admin=True)})


@bp.put("/rooms/<room_id>")
@admin_required
def update_room(room_id):
    try:
        room = Room.query.get(uuid.UUID(room_id))
    except ValueError:
        room = None
    if not room:
        return jsonify({"error": "Room not found"}), 404
    err = require_venue_access(room.venue_id)
    if err:
        return err
    data = request.get_json() or {}
    for field in ("name", "description"):
        if field in data:
            setattr(room, field, data[field])
    for field in ("max_capacity", "min_booking_minutes", "booking_increment_minutes",
                  "min_lead_time_hours", "max_advance_days"):
        if field in data:
            setattr(room, field, int(data[field]))
    if "is_active" in data:
        room.is_active = bool(data["is_active"])
    if room.max_capacity <= 0:
        return jsonify({"error": "Max capacity must be positive."}), 422
    audit(g.user.id, room.venue_id, "room.updated", "room", room.id)
    db.session.commit()
    return jsonify({"room": room.to_dict()})


@bp.post("/venues/<venue_id>/terms")
@admin_required
def publish_terms(venue_id):
    try:
        venue = Venue.query.get(uuid.UUID(venue_id))
    except ValueError:
        venue = None
    if not venue:
        return jsonify({"error": "Venue not found"}), 404
    err = require_venue_access(venue.id)
    if err:
        return err
    content = (request.get_json() or {}).get("content", "").strip()
    if not content:
        return jsonify({"error": "content is required"}), 400
    latest = (
        TermsVersion.query.filter_by(venue_id=venue.id)
        .order_by(TermsVersion.version.desc())
        .first()
    )
    terms = TermsVersion(
        venue_id=venue.id,
        version=(latest.version + 1) if latest else 1,
        content=content,
    )
    db.session.add(terms)
    audit(g.user.id, venue.id, "terms.published", "terms_version", terms.id,
          {"version": terms.version})
    db.session.commit()
    return jsonify({"terms": terms.to_dict()}), 201


# ── Export ─────────────────────────────────────────────────────────


@bp.get("/export/bookings.csv")
@admin_required
def export_bookings():
    venue, err = _venue_from_request()
    if err:
        return err
    room_ids = [r.id for r in venue.rooms]
    q = Booking.query.filter(Booking.room_id.in_(room_ids), Booking.status != "expired")
    if request.args.get("from"):
        q = q.filter(Booking.start_at >= datetime.fromisoformat(request.args["from"]))
    if request.args.get("to"):
        q = q.filter(Booking.start_at <= datetime.fromisoformat(request.args["to"]))
    bookings = q.order_by(Booking.start_at).all()

    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["ref", "room", "status", "source", "start_at", "end_at", "contact_name",
                "contact_email", "hourly_rate_gbp", "total_gbp", "paid_at", "refunded_at"])
    rooms = {r.id: r.name for r in venue.rooms}
    for b in bookings:
        w.writerow([
            b.booking_ref, rooms.get(b.room_id, ""), b.status, b.source,
            b.start_at.isoformat(), b.end_at.isoformat(), b.contact_name,
            b.contact_email or "",
            f"{b.hourly_rate_pence / 100:.2f}" if b.hourly_rate_pence is not None else "",
            f"{b.total_pence / 100:.2f}" if b.total_pence is not None else "",
            b.paid_at.isoformat() if b.paid_at else "",
            b.refunded_at.isoformat() if b.refunded_at else "",
        ])
    return Response(
        out.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={venue.slug}-bookings.csv"},
    )
