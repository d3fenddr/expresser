"""Store the latest verified pre-match quote from the schedule feed."""
import sqlalchemy as sa
from alembic import op

revision = "4bc672fb12ce"
down_revision = "904002295bff"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("fixtures", sa.Column("prematch_odds", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("fixtures", "prematch_odds")
