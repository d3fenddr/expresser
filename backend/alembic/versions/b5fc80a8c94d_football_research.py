"""Add fixture identities and evidence for offline football research."""

import sqlalchemy as sa
from alembic import op

revision = "b5fc80a8c94d"
down_revision = "af302f886e11"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "research_fixtures",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("source_id", sa.String(120), nullable=False),
        sa.Column("competition_key", sa.String(120), nullable=False),
        sa.Column("season_key", sa.String(120), nullable=False),
        sa.Column("home_key", sa.String(120), nullable=False),
        sa.Column("away_key", sa.String(120), nullable=False),
        sa.Column("canonical_fixture_id", sa.Integer, sa.ForeignKey("fixtures.id")),
        sa.UniqueConstraint("provider", "source_id"),
    )
    op.create_index("ix_research_fixture_season", "research_fixtures", ["competition_key", "season_key"])
    op.create_table(
        "research_observations",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("fixture_id", sa.Integer, sa.ForeignKey("research_fixtures.id"), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("source", sa.String(40), nullable=False),
        sa.Column("source_id", sa.String(120), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("version", sa.String(80), nullable=False),
        sa.Column("license_class", sa.String(40), nullable=False),
        sa.Column("quality", sa.String(32), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("issued_at", sa.DateTime(timezone=True)),
        sa.Column("effective_at", sa.DateTime(timezone=True)),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("fixture_id", "kind", "source", "source_id", "digest"),
    )
    op.create_index("ix_research_observation_cutoff", "research_observations", ["fixture_id", "kind", "observed_at"])


def downgrade():
    op.drop_table("research_observations")
    op.drop_table("research_fixtures")
