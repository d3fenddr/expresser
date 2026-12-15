"""Preserve the first pre-match forecast for future verification."""
from alembic import op
import sqlalchemy as sa

revision = "c7b93390e242"
down_revision = "e49f72ab130d"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "forecast_observations",
        sa.Column("fixture_id", sa.Integer, sa.ForeignKey("fixtures.id"), primary_key=True),
        sa.Column("competition_id", sa.Integer, nullable=False),
        sa.Column("home_id", sa.Integer, nullable=False),
        sa.Column("away_id", sa.Integer, nullable=False),
        sa.Column("cutoff", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kickoff", sa.DateTime(timezone=True), nullable=False),
        sa.Column("model_version", sa.String(80), nullable=False),
        sa.Column("quality", sa.String(30), nullable=False),
        sa.Column("probabilities", sa.JSON, nullable=False),
        sa.Column("provenance", sa.JSON, nullable=False),
    )


def downgrade():
    op.drop_table("forecast_observations")
