"""Open-ended recurring series with rolling materialisation.

The series row becomes the source of truth for the pattern (weekdays + times);
child bookings are only generated out to `materialized_until`, which the
availability read path extends lazily. Keeps open-ended hires to a bounded
number of rows (~one public-booking-horizon's worth).

Revision ID: 0002
Revises: 0001
Create Date: 2026-07-04
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """
        ALTER TABLE recurring_series
            ADD COLUMN start_time         time,
            ADD COLUMN end_time           time,
            ADD COLUMN weekdays           smallint[],      -- 0 = Monday .. 6 = Sunday
            ADD COLUMN materialized_until date;

        -- Existing (finite) series are fully generated already.
        UPDATE recurring_series SET materialized_until = ends_on;
        """
    )


def downgrade():
    op.execute(
        """
        ALTER TABLE recurring_series
            DROP COLUMN start_time,
            DROP COLUMN end_time,
            DROP COLUMN weekdays,
            DROP COLUMN materialized_until;
        """
    )
