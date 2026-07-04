import secrets
import uuid
from datetime import datetime, timezone

from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, ENUM, JSONB, UUID

from .extensions import db


def utcnow():
    return datetime.now(timezone.utc)


def new_booking_ref():
    # Short human ref, e.g. VER-2K7F9Q (unambiguous alphabet)
    alphabet = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
    return "VER-" + "".join(secrets.choice(alphabet) for _ in range(6))


admin_role = ENUM("venue_admin", "org_admin", name="admin_role", create_type=False)
booking_status = ENUM(
    "held", "confirmed", "cancelled", "expired", "completed",
    name="booking_status", create_type=False,
)
booking_source = ENUM(
    "online", "manual", "recurring", name="booking_source", create_type=False
)


class Organisation(db.Model):
    __tablename__ = "organisations"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = db.Column(db.Text, nullable=False)
    charity_number = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    venues = db.relationship("Venue", back_populates="organisation")


class Venue(db.Model):
    __tablename__ = "venues"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organisation_id = db.Column(UUID(as_uuid=True), db.ForeignKey("organisations.id"), nullable=False)
    name = db.Column(db.Text, nullable=False)
    slug = db.Column(db.Text, nullable=False, unique=True)
    address = db.Column(db.Text, nullable=False)
    postcode = db.Column(db.Text, nullable=False)
    what3words = db.Column(db.Text)
    manager_name = db.Column(db.Text, nullable=False)
    manager_phone = db.Column(db.Text, nullable=False)
    notification_emails = db.Column(ARRAY(db.Text), nullable=False)
    access_instructions = db.Column(db.Text)
    timezone = db.Column(db.Text, nullable=False, default="Europe/London")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    organisation = db.relationship("Organisation", back_populates="venues")
    rooms = db.relationship("Room", back_populates="venue", order_by="Room.name")

    def to_dict(self, include_rooms=False, admin=False):
        d = {
            "id": str(self.id),
            "name": self.name,
            "slug": self.slug,
            "address": self.address,
            "postcode": self.postcode,
            "what3words": self.what3words,
            "manager_name": self.manager_name,
            "manager_phone": self.manager_phone,
            "access_instructions": self.access_instructions,
            "timezone": self.timezone,
            "organisation": {
                "name": self.organisation.name,
                "charity_number": self.organisation.charity_number,
            },
        }
        if include_rooms:
            d["rooms"] = [r.to_dict() for r in self.rooms if r.is_active or admin]
        if admin:
            d["notification_emails"] = self.notification_emails
        return d


class Room(db.Model):
    __tablename__ = "rooms"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    venue_id = db.Column(UUID(as_uuid=True), db.ForeignKey("venues.id"), nullable=False)
    name = db.Column(db.Text, nullable=False)
    description = db.Column(db.Text)
    max_capacity = db.Column(db.Integer, nullable=False)
    min_booking_minutes = db.Column(db.Integer, nullable=False, default=60)
    booking_increment_minutes = db.Column(db.Integer, nullable=False, default=30)
    min_lead_time_hours = db.Column(db.Integer, nullable=False, default=24)
    max_advance_days = db.Column(db.Integer, nullable=False, default=365)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    venue = db.relationship("Venue", back_populates="rooms")

    def to_dict(self):
        return {
            "id": str(self.id),
            "venue_id": str(self.venue_id),
            "name": self.name,
            "description": self.description,
            "max_capacity": self.max_capacity,
            "min_booking_minutes": self.min_booking_minutes,
            "booking_increment_minutes": self.booking_increment_minutes,
            "min_lead_time_hours": self.min_lead_time_hours,
            "max_advance_days": self.max_advance_days,
            "is_active": self.is_active,
        }


class User(db.Model):
    __tablename__ = "users"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = db.Column(CITEXT(), nullable=False, unique=True)
    password_hash = db.Column(db.Text, nullable=False)
    full_name = db.Column(db.Text, nullable=False)
    phone = db.Column(db.Text)
    address = db.Column(db.Text)
    postcode = db.Column(db.Text)
    stripe_customer_id = db.Column(db.Text, unique=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    memberships = db.relationship("Membership", back_populates="user")

    def to_dict(self):
        return {
            "id": str(self.id),
            "email": self.email,
            "full_name": self.full_name,
            "phone": self.phone,
            "address": self.address,
            "postcode": self.postcode,
            "roles": [m.to_dict() for m in self.memberships],
        }


class Membership(db.Model):
    __tablename__ = "memberships"
    user_id = db.Column(UUID(as_uuid=True), db.ForeignKey("users.id"), primary_key=True)
    organisation_id = db.Column(UUID(as_uuid=True), db.ForeignKey("organisations.id"), primary_key=True)
    venue_id = db.Column(UUID(as_uuid=True), db.ForeignKey("venues.id"))
    role = db.Column(admin_role, nullable=False, primary_key=True)

    user = db.relationship("User", back_populates="memberships")

    def to_dict(self):
        return {
            "organisation_id": str(self.organisation_id),
            "venue_id": str(self.venue_id) if self.venue_id else None,
            "role": self.role,
        }


class RateCard(db.Model):
    __tablename__ = "rate_cards"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    room_id = db.Column(UUID(as_uuid=True), db.ForeignKey("rooms.id"), nullable=False)
    day_of_week = db.Column(db.SmallInteger, nullable=False)  # 0 = Sunday
    hourly_rate_pence = db.Column(db.Integer, nullable=False)
    effective_from = db.Column(db.Date, nullable=False)

    def to_dict(self):
        return {
            "id": str(self.id),
            "room_id": str(self.room_id),
            "day_of_week": self.day_of_week,
            "hourly_rate_pence": self.hourly_rate_pence,
            "effective_from": self.effective_from.isoformat(),
        }


class TermsVersion(db.Model):
    __tablename__ = "terms_versions"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    venue_id = db.Column(UUID(as_uuid=True), db.ForeignKey("venues.id"), nullable=False)
    version = db.Column(db.Integer, nullable=False)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    def to_dict(self):
        return {
            "id": str(self.id),
            "venue_id": str(self.venue_id),
            "version": self.version,
            "content": self.content,
            "created_at": self.created_at.isoformat(),
        }


class RecurringSeries(db.Model):
    __tablename__ = "recurring_series"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    room_id = db.Column(UUID(as_uuid=True), db.ForeignKey("rooms.id"), nullable=False)
    name = db.Column(db.Text, nullable=False)
    rrule = db.Column(db.Text, nullable=False)
    starts_on = db.Column(db.Date, nullable=False)
    ends_on = db.Column(db.Date)  # NULL = open-ended (materialised on a rolling horizon)
    start_time = db.Column(db.Time)
    end_time = db.Column(db.Time)
    weekdays = db.Column(ARRAY(db.SmallInteger))  # 0 = Monday .. 6 = Sunday
    materialized_until = db.Column(db.Date)  # instances exist up to this date
    notes = db.Column(db.Text)
    created_by = db.Column(UUID(as_uuid=True), db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    def to_dict(self):
        return {
            "id": str(self.id),
            "room_id": str(self.room_id),
            "name": self.name,
            "rrule": self.rrule,
            "starts_on": self.starts_on.isoformat(),
            "ends_on": self.ends_on.isoformat() if self.ends_on else None,
            "start_time": self.start_time.isoformat("minutes") if self.start_time else None,
            "end_time": self.end_time.isoformat("minutes") if self.end_time else None,
            "weekdays": list(self.weekdays) if self.weekdays is not None else None,
            "materialized_until": (
                self.materialized_until.isoformat() if self.materialized_until else None
            ),
            "notes": self.notes,
        }


class Booking(db.Model):
    __tablename__ = "bookings"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    booking_ref = db.Column(db.Text, nullable=False, unique=True, default=new_booking_ref)
    room_id = db.Column(UUID(as_uuid=True), db.ForeignKey("rooms.id"), nullable=False)
    user_id = db.Column(UUID(as_uuid=True), db.ForeignKey("users.id"))
    source = db.Column(booking_source, nullable=False, default="online")
    recurring_series_id = db.Column(UUID(as_uuid=True), db.ForeignKey("recurring_series.id"))
    status = db.Column(booking_status, nullable=False, default="held")

    start_at = db.Column(db.DateTime(timezone=True), nullable=False)
    end_at = db.Column(db.DateTime(timezone=True), nullable=False)
    locked_until = db.Column(db.DateTime(timezone=True))

    contact_name = db.Column(db.Text, nullable=False)
    contact_email = db.Column(CITEXT())
    contact_phone = db.Column(db.Text)
    event_description = db.Column(db.Text)

    alcohol_present = db.Column(db.Boolean, nullable=False, default=False)
    alcohol_sold = db.Column(db.Boolean, nullable=False, default=False)
    ten_declared_at = db.Column(db.DateTime(timezone=True))
    ten_applicant_name = db.Column(db.Text)
    ten_applicant_phone = db.Column(db.Text)

    terms_version_id = db.Column(UUID(as_uuid=True), db.ForeignKey("terms_versions.id"))
    terms_accepted_at = db.Column(db.DateTime(timezone=True))

    hourly_rate_pence = db.Column(db.Integer)
    total_pence = db.Column(db.Integer)
    stripe_payment_intent_id = db.Column(db.Text, unique=True)
    paid_at = db.Column(db.DateTime(timezone=True))
    refunded_at = db.Column(db.DateTime(timezone=True))
    stripe_refund_id = db.Column(db.Text)

    cancelled_at = db.Column(db.DateTime(timezone=True))
    cancelled_by = db.Column(UUID(as_uuid=True), db.ForeignKey("users.id"))
    cancellation_note = db.Column(db.Text)

    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    room = db.relationship("Room")
    recurring_series = db.relationship("RecurringSeries")
    terms_version = db.relationship("TermsVersion")

    def to_dict(self, admin=False):
        d = {
            "id": str(self.id),
            "booking_ref": self.booking_ref,
            "room_id": str(self.room_id),
            "room_name": self.room.name if self.room else None,
            "venue_id": str(self.room.venue_id) if self.room else None,
            "source": self.source,
            "status": self.status,
            "start_at": self.start_at.isoformat(),
            "end_at": self.end_at.isoformat(),
            "locked_until": self.locked_until.isoformat() if self.locked_until else None,
            "contact_name": self.contact_name,
            "contact_email": self.contact_email,
            "contact_phone": self.contact_phone,
            "event_description": self.event_description,
            "alcohol_present": self.alcohol_present,
            "alcohol_sold": self.alcohol_sold,
            "ten_declared_at": self.ten_declared_at.isoformat() if self.ten_declared_at else None,
            "ten_applicant_name": self.ten_applicant_name,
            "ten_applicant_phone": self.ten_applicant_phone,
            "terms_accepted_at": self.terms_accepted_at.isoformat() if self.terms_accepted_at else None,
            "hourly_rate_pence": self.hourly_rate_pence,
            "total_pence": self.total_pence,
            "paid_at": self.paid_at.isoformat() if self.paid_at else None,
            "refunded_at": self.refunded_at.isoformat() if self.refunded_at else None,
            "cancelled_at": self.cancelled_at.isoformat() if self.cancelled_at else None,
            "created_at": self.created_at.isoformat(),
        }
        if admin:
            d["user_id"] = str(self.user_id) if self.user_id else None
            d["recurring_series_id"] = (
                str(self.recurring_series_id) if self.recurring_series_id else None
            )
            d["recurring_series_name"] = (
                self.recurring_series.name if self.recurring_series else None
            )
            d["stripe_payment_intent_id"] = self.stripe_payment_intent_id
            d["cancellation_note"] = self.cancellation_note
        return d


class Blackout(db.Model):
    __tablename__ = "blackouts"
    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    venue_id = db.Column(UUID(as_uuid=True), db.ForeignKey("venues.id"), nullable=False)
    room_id = db.Column(UUID(as_uuid=True), db.ForeignKey("rooms.id"))
    start_at = db.Column(db.DateTime(timezone=True), nullable=False)
    end_at = db.Column(db.DateTime(timezone=True), nullable=False)
    reason = db.Column(db.Text, nullable=False)
    created_by = db.Column(UUID(as_uuid=True), db.ForeignKey("users.id"), nullable=False)

    def to_dict(self):
        return {
            "id": str(self.id),
            "venue_id": str(self.venue_id),
            "room_id": str(self.room_id) if self.room_id else None,
            "start_at": self.start_at.isoformat(),
            "end_at": self.end_at.isoformat(),
            "reason": self.reason,
        }


class AuditLog(db.Model):
    __tablename__ = "audit_log"
    id = db.Column(db.BigInteger, primary_key=True, autoincrement=True)
    actor_user_id = db.Column(UUID(as_uuid=True), db.ForeignKey("users.id"))
    venue_id = db.Column(UUID(as_uuid=True), db.ForeignKey("venues.id"))
    action = db.Column(db.Text, nullable=False)
    entity_type = db.Column(db.Text, nullable=False)
    entity_id = db.Column(UUID(as_uuid=True))
    details = db.Column(JSONB)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)


def audit(actor_user_id, venue_id, action, entity_type, entity_id=None, details=None):
    db.session.add(
        AuditLog(
            actor_user_id=actor_user_id,
            venue_id=venue_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details,
        )
    )
