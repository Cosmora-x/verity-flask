"""Seed a demo organisation, venue, rooms, rates, terms and users for local dev.

Run: python seed.py
Idempotent — safe to run repeatedly.

Accounts:
  admin@verityone.dev / admin1234   (org admin)
  hazel@verityone.dev / hazel1234   (venue admin)
  customer@verityone.dev / customer1234
"""
from datetime import date

from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import (
    Membership, Organisation, RateCard, Room, TermsVersion, User, Venue,
)

TERMS = """Terms & Conditions of Hire — Sawbridgeworth Young People's Recreation Club

1. The hirer must be over 18 and accepts full responsibility for the condition
   of the premises, fixtures and fittings for the duration of the hire.
2. The hire window includes half an hour before and after the event for set-up
   and clear-up. The hall is opened at the start time and closed at the end time.
3. Failure to vacate at the agreed time incurs an excess fee at the minimum
   hourly hire rate.
4. Any helium balloons must be burst on site or removed from the premises
   (they damage the ceiling fans).
5. Alcohol may only be sold or supplied (including a pay bar, drink included in
   a ticket price, or by donation) if the hirer has obtained a Temporary Event
   Notice (TEN) from the local council before the event.
6. The premises must be left clean and tidy, with all rubbish removed.
7. Any breach of these terms may jeopardise future use of the premises by the
   hirer or any associated group.
"""


def get_or_create(model, defaults=None, **kwargs):
    obj = model.query.filter_by(**kwargs).first()
    if obj:
        return obj, False
    obj = model(**{**kwargs, **(defaults or {})})
    db.session.add(obj)
    db.session.flush()
    return obj, True


def main():
    app = create_app()
    with app.app_context():
        org, _ = get_or_create(
            Organisation,
            name="Sawbridgeworth Young People's Recreation Club",
            defaults={"charity_number": "302466"},
        )
        venue, _ = get_or_create(
            Venue,
            slug="bullfields",
            defaults={
                "organisation_id": org.id,
                "name": "Bullfields Community Hall",
                "address": "Bullfields, Cutforth Road, Sawbridgeworth",
                "postcode": "CM21 9DB",
                "what3words": "richer.wool.miss",
                "manager_name": "Hazel Verity",
                "manager_phone": "07700 900123",
                "notification_emails": ["hazel@verityone.dev"],
                "access_instructions": (
                    "Keys are in the key safe by the main door — the code is sent "
                    "by text on the morning of your hire. Please return keys to the "
                    "safe and check all windows are closed before leaving."
                ),
            },
        )
        main_hall, _ = get_or_create(
            Room,
            venue_id=venue.id,
            name="Main Hall",
            defaults={
                "description": (
                    "Our light and airy main hall with polished wooden floor, stage "
                    "area, ceiling fans and direct access to the kitchen. Perfect for "
                    "parties, classes and community events."
                ),
                "max_capacity": 120,
            },
        )
        meeting_room, _ = get_or_create(
            Room,
            venue_id=venue.id,
            name="Meeting Room",
            defaults={
                "description": (
                    "A cosy carpeted room seating up to 20 — ideal for committee "
                    "meetings, small classes and clubs."
                ),
                "max_capacity": 20,
                "min_booking_minutes": 60,
            },
        )

        eff = date(2026, 1, 1)
        # 0=Sun..6=Sat; Mon-Thu £15/hr, Fri-Sun £30/hr for the hall
        hall_rates = {0: 3000, 1: 1500, 2: 1500, 3: 1500, 4: 1500, 5: 3000, 6: 3000}
        room_rates = {0: 1200, 1: 900, 2: 900, 3: 900, 4: 900, 5: 1200, 6: 1200}
        for room, rates in ((main_hall, hall_rates), (meeting_room, room_rates)):
            for dow, pence in rates.items():
                get_or_create(
                    RateCard,
                    room_id=room.id,
                    day_of_week=dow,
                    effective_from=eff,
                    defaults={"hourly_rate_pence": pence},
                )

        get_or_create(
            TermsVersion,
            venue_id=venue.id,
            version=1,
            defaults={"content": TERMS},
        )

        def make_user(email, password, full_name, phone=None):
            user, created = get_or_create(
                User,
                email=email,
                defaults={
                    "password_hash": generate_password_hash(password),
                    "full_name": full_name,
                    "phone": phone,
                },
            )
            return user

        admin = make_user("admin@verityone.dev", "admin1234", "Org Admin")
        hazel = make_user("hazel@verityone.dev", "hazel1234", "Hazel Verity", "07700 900123")
        make_user("customer@verityone.dev", "customer1234", "Casey Customer", "07700 900456")

        get_or_create(
            Membership,
            user_id=admin.id, organisation_id=org.id, role="org_admin",
            defaults={"venue_id": None},
        )
        get_or_create(
            Membership,
            user_id=hazel.id, organisation_id=org.id, role="venue_admin",
            defaults={"venue_id": venue.id},
        )

        db.session.commit()
        print("Seeded: SYPRC / Bullfields Community Hall (Main Hall + Meeting Room)")
        print("  org admin:   admin@verityone.dev / admin1234")
        print("  venue admin: hazel@verityone.dev / hazel1234")
        print("  customer:    customer@verityone.dev / customer1234")


if __name__ == "__main__":
    main()
