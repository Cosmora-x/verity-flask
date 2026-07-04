"""Initial schema — spec section 9, verbatim.

Revision ID: 0001
Revises:
Create Date: 2026-07-04
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA_SQL = r"""
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE EXTENSION IF NOT EXISTS citext;

CREATE TABLE organisations (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name            text NOT NULL,
    charity_number  text,
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE venues (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organisation_id     uuid NOT NULL REFERENCES organisations(id),
    name                text NOT NULL,
    slug                text NOT NULL UNIQUE,
    address             text NOT NULL,
    postcode            text NOT NULL,
    what3words          text,
    manager_name        text NOT NULL,
    manager_phone       text NOT NULL,
    notification_emails text[] NOT NULL,
    access_instructions text,
    timezone            text NOT NULL DEFAULT 'Europe/London',
    created_at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE rooms (
    id                        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    venue_id                  uuid NOT NULL REFERENCES venues(id),
    name                      text NOT NULL,
    description               text,
    max_capacity              integer NOT NULL CHECK (max_capacity > 0),
    min_booking_minutes       integer NOT NULL DEFAULT 60,
    booking_increment_minutes integer NOT NULL DEFAULT 30,
    min_lead_time_hours       integer NOT NULL DEFAULT 24,
    max_advance_days          integer NOT NULL DEFAULT 365,
    is_active                 boolean NOT NULL DEFAULT true
);

CREATE TABLE users (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email              citext NOT NULL UNIQUE,
    password_hash      text NOT NULL,
    full_name          text NOT NULL,
    phone              text,
    address            text,
    postcode           text,
    stripe_customer_id text UNIQUE,
    created_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TYPE admin_role AS ENUM ('venue_admin', 'org_admin');

CREATE TABLE memberships (
    user_id         uuid NOT NULL REFERENCES users(id),
    organisation_id uuid NOT NULL REFERENCES organisations(id),
    venue_id        uuid REFERENCES venues(id),
    role            admin_role NOT NULL,
    PRIMARY KEY (user_id, organisation_id, role),
    CHECK ( (role = 'org_admin' AND venue_id IS NULL)
         OR (role = 'venue_admin' AND venue_id IS NOT NULL) )
);

CREATE TABLE rate_cards (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    room_id           uuid NOT NULL REFERENCES rooms(id),
    day_of_week       smallint NOT NULL CHECK (day_of_week BETWEEN 0 AND 6),
    hourly_rate_pence integer NOT NULL CHECK (hourly_rate_pence >= 0),
    effective_from    date NOT NULL,
    UNIQUE (room_id, day_of_week, effective_from)
);

CREATE TABLE terms_versions (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    venue_id   uuid NOT NULL REFERENCES venues(id),
    version    integer NOT NULL,
    content    text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (venue_id, version)
);

CREATE TYPE booking_status AS ENUM
    ('held', 'confirmed', 'cancelled', 'expired', 'completed');

CREATE TYPE booking_source AS ENUM
    ('online', 'manual', 'recurring');

CREATE TABLE recurring_series (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    room_id    uuid NOT NULL REFERENCES rooms(id),
    name       text NOT NULL,
    rrule      text NOT NULL,
    starts_on  date NOT NULL,
    ends_on    date,
    notes      text,
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE bookings (
    id                       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    booking_ref              text NOT NULL UNIQUE,
    room_id                  uuid NOT NULL REFERENCES rooms(id),
    user_id                  uuid REFERENCES users(id),
    source                   booking_source NOT NULL DEFAULT 'online',
    recurring_series_id      uuid REFERENCES recurring_series(id),
    status                   booking_status NOT NULL DEFAULT 'held',

    start_at                 timestamptz NOT NULL,
    end_at                   timestamptz NOT NULL,
    locked_until             timestamptz,

    contact_name             text NOT NULL,
    contact_email            citext,
    contact_phone            text,
    event_description        text,

    alcohol_present          boolean NOT NULL DEFAULT false,
    alcohol_sold             boolean NOT NULL DEFAULT false,
    ten_declared_at          timestamptz,
    ten_applicant_name       text,
    ten_applicant_phone      text,

    terms_version_id         uuid REFERENCES terms_versions(id),
    terms_accepted_at        timestamptz,

    hourly_rate_pence        integer,
    total_pence              integer,
    stripe_payment_intent_id text UNIQUE,
    paid_at                  timestamptz,
    refunded_at              timestamptz,
    stripe_refund_id         text,

    cancelled_at             timestamptz,
    cancelled_by             uuid REFERENCES users(id),
    cancellation_note        text,

    created_at               timestamptz NOT NULL DEFAULT now(),

    CHECK (end_at > start_at),
    CHECK (status <> 'held' OR locked_until IS NOT NULL),
    CHECK (NOT alcohol_sold OR alcohol_present),
    CHECK (NOT alcohol_sold OR ten_declared_at IS NOT NULL OR source <> 'online')
);

ALTER TABLE bookings ADD CONSTRAINT bookings_no_overlap
    EXCLUDE USING gist (
        room_id WITH =,
        tstzrange(start_at, end_at) WITH &&
    )
    WHERE (status IN ('held', 'confirmed'));

CREATE INDEX idx_bookings_room_time ON bookings (room_id, start_at);
CREATE INDEX idx_bookings_user ON bookings (user_id) WHERE user_id IS NOT NULL;

CREATE TABLE blackouts (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    venue_id   uuid NOT NULL REFERENCES venues(id),
    room_id    uuid REFERENCES rooms(id),
    start_at   timestamptz NOT NULL,
    end_at     timestamptz NOT NULL,
    reason     text NOT NULL,
    created_by uuid NOT NULL REFERENCES users(id),
    CHECK (end_at > start_at)
);

CREATE TABLE audit_log (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_user_id uuid REFERENCES users(id),
    venue_id      uuid REFERENCES venues(id),
    action        text NOT NULL,
    entity_type   text NOT NULL,
    entity_id     uuid,
    details       jsonb,
    created_at    timestamptz NOT NULL DEFAULT now()
);
"""


def upgrade():
    op.execute(SCHEMA_SQL)


def downgrade():
    op.execute(
        """
        DROP TABLE IF EXISTS audit_log, blackouts, bookings, recurring_series,
            terms_versions, rate_cards, memberships, users, rooms, venues,
            organisations CASCADE;
        DROP TYPE IF EXISTS booking_source, booking_status, admin_role;
        """
    )
