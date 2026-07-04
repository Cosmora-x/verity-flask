from zoneinfo import ZoneInfo

from ..models import RateCard


def rate_for(room, local_date):
    """Latest rate with effective_from <= booking date, for that room + day of week.
    day_of_week: 0 = Sunday (per schema)."""
    dow = (local_date.weekday() + 1) % 7  # python Mon=0 -> spec Sun=0
    return (
        RateCard.query.filter(
            RateCard.room_id == room.id,
            RateCard.day_of_week == dow,
            RateCard.effective_from <= local_date,
        )
        .order_by(RateCard.effective_from.desc())
        .first()
    )


def quote(room, start_at, end_at):
    """Price a booking: hourly rate for the (local) start date's day of week x duration."""
    tz = ZoneInfo(room.venue.timezone)
    local_date = start_at.astimezone(tz).date()
    rate = rate_for(room, local_date)
    if rate is None:
        return None
    hours = (end_at - start_at).total_seconds() / 3600
    total = round(rate.hourly_rate_pence * hours)
    return {
        "hourly_rate_pence": rate.hourly_rate_pence,
        "hours": hours,
        "total_pence": total,
    }
