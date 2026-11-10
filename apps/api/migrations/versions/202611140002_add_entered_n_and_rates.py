"""add entered_n and split expiry rates

Revision ID: 202611140002
Revises: 202611140001
Create Date: 2026-11-14 00:02:00.000000

"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "202611140002"
down_revision: str | None = "202611140001"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

RATIO = sa.Numeric(precision=10, scale=6)


def upgrade():
    op.add_column(
        "setup_calibration", sa.Column("entered_n", sa.Integer(), nullable=True)
    )
    op.add_column(
        "setup_calibration", sa.Column("fill_rate", RATIO, nullable=True)
    )
    op.add_column(
        "setup_calibration",
        sa.Column("expired_unfilled_rate", RATIO, nullable=True),
    )
    op.add_column(
        "setup_calibration",
        sa.Column("horizon_expiry_rate", RATIO, nullable=True),
    )
    
    # Backfill: For existing rows, set entered_n = n (conservative estimate)
    # and compute rates. This is a one-time migration.
    op.execute(sa.text("""
        update setup_calibration set
            entered_n = n,
            fill_rate = 1.0,
            expired_unfilled_rate = 0.0,
            horizon_expiry_rate = expiry_rate
        where entered_n is null
    """))
    
    # Make columns not null after backfill
    op.alter_column('setup_calibration', 'entered_n', nullable=False)
    op.alter_column('setup_calibration', 'fill_rate', nullable=False)
    op.alter_column('setup_calibration', 'expired_unfilled_rate', nullable=False)
    op.alter_column('setup_calibration', 'horizon_expiry_rate', nullable=False)
    
    # Drop old expiry_rate column
    op.drop_column('setup_calibration', 'expiry_rate')


def downgrade():
    # Restore expiry_rate as sum of expired_unfilled_rate and horizon_expiry_rate
    op.add_column('setup_calibration', sa.Column('expiry_rate', RATIO, nullable=True))
    op.execute(sa.text("""
        update setup_calibration set
            expiry_rate = expired_unfilled_rate + horizon_expiry_rate
    """))
    op.alter_column('setup_calibration', 'expiry_rate', nullable=False)
    
    op.drop_column('setup_calibration', 'horizon_expiry_rate')
    op.drop_column('setup_calibration', 'expired_unfilled_rate')
    op.drop_column('setup_calibration', 'fill_rate')
    op.drop_column('setup_calibration', 'entered_n')
