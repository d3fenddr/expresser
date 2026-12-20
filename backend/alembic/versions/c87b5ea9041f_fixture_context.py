"""Keep verified stage and result details separate from regulation scores."""

import sqlalchemy as sa
from alembic import op

revision = "c87b5ea9041f"
down_revision = "b5fc80a8c94d"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("fixtures", sa.Column("stage", sa.String(40)))
    op.add_column("fixtures", sa.Column("stage_group", sa.String(40)))
    op.add_column("fixtures", sa.Column("result_detail", sa.JSON(none_as_null=True)))
    op.create_table("standings_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("competition_id", sa.Integer(), sa.ForeignKey("competitions.id"), nullable=False),
        sa.Column("season", sa.String(30), nullable=False),
        sa.Column("stage", sa.String(40), nullable=False),
        sa.Column("stage_group", sa.String(40), nullable=False),
        sa.Column("provider", sa.String(80), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rows", sa.JSON(), nullable=False),
        sa.UniqueConstraint("competition_id", "season", "stage", "stage_group", "provider", "observed_at"))


def downgrade():
    op.drop_table("standings_snapshots")
    op.drop_column("fixtures", "result_detail")
    op.drop_column("fixtures", "stage_group")
    op.drop_column("fixtures", "stage")
