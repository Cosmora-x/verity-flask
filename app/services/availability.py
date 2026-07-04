from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_

from ..extensions import db
from ..models import Blackout, Booking


def live_booking_filter(now=None):
    """A slot is blocked by a CONFIRMED booking or a HELD one whose lock is live.
    Expired-but-not-yet-flipped holds never count (lazy expiry, spec 3.6)."""
    now = now or datetime.now(timezone.utc)
    return or_(
        Booking.status == "confirmed",
        and_(Booking.status == "held", Booking.locked_until > now),
    )


def expire_stale_holds(room_id):
    """Opportunistically flip stale holds so the exclusion constraint frees the slot
    before we insert a new hold (spec 9.1)."""
    now = datetime.now(timezone.utc)
    db.session.execute(
        db.text(
            "UPDATE bookings SET status = 'expired' "
            "WHERE room_id = :room_id AND status = 'held' AND locked_until < :now"
        ),
        {"room_id": str(room_id), "now": now},
    )


def busy_intervals(room, day_start_utc, day_end_utc):
    """Blocked intervals for a room in a UTC window: live bookings + blackouts.
    Anonymous — never reveals who booked."""
    now = datetime.now(timezone.utc)
    bookings = Booking.query.filter(
        Booking.room_id == room.id,
        Booking.start_at < day_end_utc,
        Booking.end_at > day_start_utc,
        live_booking_filter(now),
    ).all()
    blackouts = Blackout.query.filter(
        Blackout.venue_id == room.venue_id,
        or_(Blackout.room_id == room.id, Blackout.room_id.is_(None)),
        Blackout.start_at < day_end_utc,
        Blackout.end_at > day_start_utc,
    ).all()

    intervals = []
    for b in bookings:
        kind = "reserved" if b.status == "held" else "booked"
        intervals.append({"start_at": b.start_at.isoformat(), "end_at": b.end_at.isoformat(), "type": kind})
    for bl in blackouts:
        intervals.append({"start_at": bl.start_at.isoformat(), "end_at": bl.end_at.isoformat(), "type": "blackout"})
    return intervals


def local_day_window(room, date_obj, open_hour, close_hour):
    """UTC window for [open_hour, close_hour] of a venue-local date (BST-safe)."""
    tz = ZoneInfo(room.venue.timezone)
    start_local = datetime(date_obj.year, date_obj.month, date_obj.day, open_hour, tzinfo=tz)
    end_local = datetime(date_obj.year, date_obj.month, date_obj.day, close_hour, tzinfo=tz)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def validate_slot(room, start_at, end_at, open_hour, close_hour, skip_lead_time=False):
    """Booking-rule checks (overlap is enforced by the DB exclusion constraint).
    Returns an error string or None."""
    now = datetime.now(timezone.utc)
    if end_at <= start_at:
        return "End time must be after start time."

    tz = ZoneInfo(room.venue.timezone)
    start_local = start_at.astimezone(tz)
    end_local = end_at.astimezone(tz)

    if start_local.date() != end_local.date() and not (
        end_local.hour == 0 and end_local.minute == 0
    ):
        return "Bookings must start and end on the same day."
    if start_local.hour < open_hour or (
        end_local.date() == start_local.date()
        and (end_local.hour > close_hour or (end_local.hour == close_hour and end_local.minute > 0))
    ):
        return f"Bookings are available between {open_hour:02d}:00 and {close_hour:02d}:00."

    duration_min = (end_at - start_at).total_seconds() / 60
    if duration_min < room.min_booking_minutes:
        return f"Minimum booking is {room.min_booking_minutes} minutes."
    inc = room.booking_increment_minutes
    if start_local.minute % inc != 0 or duration_min % inc != 0:
        return f"Times must be in {inc}-minute increments."

    if not skip_lead_time:
        if start_at < now + timedelta(hours=room.min_lead_time_hours):
            return f"Bookings must be made at least {room.min_lead_time_hours} hours in advance."
        if start_at > now + timedelta(days=room.max_advance_days):
            return f"Bookings open {room.max_advance_days} days ahead at most."

    blackout = Blackout.query.filter(
        Blackout.venue_id == room.venue_id,
        or_(Blackout.room_id == room.id, Blackout.room_id.is_(None)),
        Blackout.start_at < end_at,
        Blackout.end_at > start_at,
    ).first()
    if blackout:
        return "This time is unavailable."
    return None
