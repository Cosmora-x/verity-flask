"""Recurring-series materialisation.

An open-ended series (ends_on IS NULL) never generates unbounded rows: child
bookings are only created out to `materialized_until` — at least the room's
public booking horizon (max_advance_days) — and topped up lazily whenever an
availability read or admin calendar looks past that mark. Same
no-background-job philosophy as slot-hold expiry (spec 3.6).
"""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import Booking, RecurringSeries
from .availability import live_booking_filter


def generate_instances(series, room, gen_from, gen_until, exclusions=frozenset()):
    """Create confirmed child bookings for every pattern day in
    [gen_from, gen_until]. Clashing dates are skipped and reported.
    Rows are added to the session; the caller commits."""
    tz = ZoneInfo(room.venue.timezone)
    now = datetime.now(timezone.utc)
    created, skipped = 0, []
    d = max(series.starts_on, gen_from)
    while d <= gen_until:
        if d.weekday() in series.weekdays and d not in exclusions:
            start_at = datetime.combine(d, series.start_time, tzinfo=tz).astimezone(timezone.utc)
            end_at = datetime.combine(d, series.end_time, tzinfo=tz).astimezone(timezone.utc)
            clash = Booking.query.filter(
                Booking.room_id == room.id,
                Booking.start_at < end_at,
                Booking.end_at > start_at,
                live_booking_filter(now),
            ).first()
            if clash:
                skipped.append(d.isoformat())
            else:
                db.session.add(Booking(
                    room_id=room.id,
                    source="recurring",
                    recurring_series_id=series.id,
                    status="confirmed",
                    start_at=start_at,
                    end_at=end_at,
                    contact_name=series.name,
                    event_description=series.notes,
                ))
                created += 1
        d += timedelta(days=1)
    return created, skipped


def horizon_for(room, at_least=None):
    """How far ahead instances must exist: the public booking horizon, or
    further if someone is actually looking at a later date."""
    target = date.today() + timedelta(days=room.max_advance_days)
    if at_least and at_least > target:
        target = at_least
    return target


def ensure_materialized(room, upto):
    """Top up open-ended series on this room so instances exist through `upto`.
    Cheap no-op in the common case (one indexed query on a tiny table)."""
    stale = RecurringSeries.query.filter(
        RecurringSeries.room_id == room.id,
        RecurringSeries.ends_on.is_(None),
        RecurringSeries.weekdays.isnot(None),
        RecurringSeries.materialized_until < upto,
    ).all()
    if not stale:
        return
    for series in stale:
        target = horizon_for(room, at_least=upto)
        generate_instances(
            series, room,
            gen_from=series.materialized_until + timedelta(days=1),
            gen_until=target,
        )
        series.materialized_until = target
    try:
        db.session.commit()
    except IntegrityError:
        # A concurrent request materialised the same window first — theirs won.
        db.session.rollback()
