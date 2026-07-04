"""Email notifications. EMAIL_MODE=console logs instead of sending (dev).
Swap send() for SendGrid dynamic templates in live mode."""
from flask import current_app


def _fmt_money(pence):
    return f"£{pence / 100:.2f}" if pence is not None else "-"


def send(to, subject, body):
    if current_app.config["EMAIL_MODE"] == "console":
        current_app.logger.info(
            "\n=== EMAIL (console mode) ===\nTo: %s\nSubject: %s\n---\n%s\n===========================",
            to, subject, body,
        )
        return
    raise NotImplementedError("SendGrid live mode not wired yet")


def booking_confirmed(booking):
    venue = booking.room.venue
    org = venue.organisation
    hours = (booking.end_at - booking.start_at).total_seconds() / 3600
    body = f"""Your booking is confirmed!

Reference:  {booking.booking_ref}
Venue:      {venue.name}
Room:       {booking.room.name}
When:       {booking.start_at.isoformat()} to {booking.end_at.isoformat()}
Price:      {_fmt_money(booking.hourly_rate_pence)}/hr x {hours:g} hrs = {_fmt_money(booking.total_pence)}

Your hire window includes half an hour before and after your event for
set-up and clear-up — the hall is opened at your start time and closed at
your end time.

Key reminders: helium balloons must be burst on site or removed (ceiling
fan damage); please vacate on time (excess fees apply); you are responsible
for the condition of the premises during your hire.

On the day: {venue.manager_name}, {venue.manager_phone}
Find us: {venue.address}, {venue.postcode}
what3words: {venue.what3words or "-"}
{("Access: " + venue.access_instructions) if venue.access_instructions else ""}

Cancellation: self-serve up to 48 hours before your hire starts (full
refund) from your account. Within 48 hours, please phone {venue.manager_name}.

{org.name} — Registered Charity No. {org.charity_number or "-"}"""
    if booking.contact_email:
        send(booking.contact_email, f"Booking confirmed — {booking.booking_ref}", body)
    manager_notification(booking)


def manager_notification(booking):
    venue = booking.room.venue
    alcohol = "No"
    if booking.alcohol_present:
        alcohol = "Yes (sold/supplied — TEN declared)" if booking.alcohol_sold else "Yes (not sold)"
    body = f"""New booking — please review

Reference: {booking.booking_ref}
Room:      {booking.room.name}
When:      {booking.start_at.isoformat()} to {booking.end_at.isoformat()}
Hirer:     {booking.contact_name} ({booking.contact_email or "-"}, {booking.contact_phone or "-"})
Event:     {booking.event_description or "-"}
Alcohol:   {alcohol}
TEN applicant: {booking.ten_applicant_name or "-"} ({booking.ten_applicant_phone or "-"})
Paid:      {_fmt_money(booking.total_pence)}"""
    for email in venue.notification_emails:
        send(email, f"New booking — please review — {booking.booking_ref}", body)


def booking_cancelled(booking, refunded):
    venue = booking.room.venue
    refund_line = (
        f"A full refund of {_fmt_money(booking.total_pence)} is on its way to your card."
        if refunded else "No payment was taken for this booking."
    )
    if booking.contact_email:
        send(
            booking.contact_email,
            f"Booking cancelled — {booking.booking_ref}",
            f"Your booking {booking.booking_ref} at {venue.name} has been cancelled.\n{refund_line}",
        )
    for email in venue.notification_emails:
        send(
            email,
            f"Booking cancelled — {booking.booking_ref}",
            f"Booking {booking.booking_ref} ({booking.contact_name}, "
            f"{booking.start_at.isoformat()}) has been cancelled. Refunded: {refunded}",
        )
