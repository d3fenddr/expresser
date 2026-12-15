"""Allow immutable forecast snapshots for multiple horizons and scheduled starts."""
from alembic import op
import sqlalchemy as sa

revision = "af302f886e11"
down_revision = "c7b93390e242"
branch_labels = None
depends_on = None

TABLE = "forecast_observations"
PK = "forecast_observations_pkey"
CONVENTION = {"pk": "%(table_name)s_pkey"}


def upgrade():
    with op.batch_alter_table(TABLE, naming_convention=CONVENTION) as batch:
        batch.add_column(sa.Column("horizon_hours", sa.Integer(), nullable=False, server_default="0"))
        batch.drop_constraint(PK, type_="primary")
        batch.create_primary_key(PK, ["fixture_id", "horizon_hours", "kickoff"])


def downgrade():
    observations = sa.table(TABLE, sa.column("horizon_hours", sa.Integer()))
    if op.get_bind().scalar(sa.select(sa.func.count()).select_from(observations)
                            .where(observations.c.horizon_hours != 0)):
        raise RuntimeError("Cannot downgrade forecast horizons while newer immutable observations are present.")
    with op.batch_alter_table(TABLE, naming_convention=CONVENTION) as batch:
        batch.drop_constraint(PK, type_="primary")
        batch.create_primary_key(PK, ["fixture_id"])
        batch.drop_column("horizon_hours")
