import uuid
from datetime import date, datetime

from flask import Blueprint, current_app, jsonify, request

from ..models import RateCard, Room, TermsVersion, Venue
from ..services.availability import busy_intervals, local_day_window
from ..services.pricing import quote
from ..services.recurring import ensure_materialized

bp = Blueprint("public", __name__, url_prefix="/api")


@bp.get("/venues")
def list_venues():
    venues = Venue.query.order_by(Venue.name).all()
    return jsonify({"venues": [v.to_dict(include_rooms=True) for v in venues]})


@bp.get("/venues/<slug>")
def venue_detail(slug):
    venue = Venue.query.filter_by(slug=slug).first()
    if not venue:
        return jsonify({"error": "Venue not found"}), 404
    terms = (
        TermsVersion.query.filter_by(venue_id=venue.id)
        .order_by(TermsVersion.version.desc())
        .first()
    )
    d = venue.to_dict(include_rooms=True)
    d["terms"] = terms.to_dict() if terms else None
    return jsonify({"venue": d})


def _get_room_or_404(room_id):
    try:
        rid = uuid.UUID(room_id)
    except ValueError:
        return None
    room = Room.query.get(rid)
    return room if room and room.is_active else None


@bp.get("/rooms/<room_id>/availability")
def availability(room_id):
    room = _get_room_or_404(room_id)
    if not room:
        return jsonify({"error": "Room not found"}), 404
    try:
        day = date.fromisoformat(request.args.get("date", ""))
    except ValueError:
        return jsonify({"error": "date=YYYY-MM-DD is required"}), 400

    open_h = current_app.config["DAY_OPEN_HOUR"]
    close_h = current_app.config["DAY_CLOSE_HOUR"]
    # Open-ended recurring hires are materialised lazily — make sure their
    # instances exist for the day being viewed before reading availability.
    ensure_materialized(room, day)
    day_start, day_end = local_day_window(room, day, open_h, close_h)
    return jsonify({
        "date": day.isoformat(),
        "open_hour": open_h,
        "close_hour": close_h,
        "day_start_utc": day_start.isoformat(),
        "day_end_utc": day_end.isoformat(),
        "busy": busy_intervals(room, day_start, day_end),
        "room": room.to_dict(),
    })


@bp.get("/rooms/<room_id>/rates")
def rates(room_id):
    room = _get_room_or_404(room_id)
    if not room:
        return jsonify({"error": "Room not found"}), 404
    today = date.today()
    current = {}
    for dow in range(7):
        rc = (
            RateCard.query.filter(
                RateCard.room_id == room.id,
                RateCard.day_of_week == dow,
                RateCard.effective_from <= today,
            )
            .order_by(RateCard.effective_from.desc())
            .first()
        )
        if rc:
            current[dow] = rc.hourly_rate_pence
    return jsonify({"rates": current})


@bp.post("/rooms/<room_id>/quote")
def price_quote(room_id):
    room = _get_room_or_404(room_id)
    if not room:
        return jsonify({"error": "Room not found"}), 404
    data = request.get_json() or {}
    try:
        start_at = datetime.fromisoformat(data["start_at"])
        end_at = datetime.fromisoformat(data["end_at"])
    except (KeyError, ValueError):
        return jsonify({"error": "start_at and end_at (ISO 8601) are required"}), 400
    q = quote(room, start_at, end_at)
    if q is None:
        return jsonify({"error": "No rate is set for that day."}), 422
    return jsonify(q)
