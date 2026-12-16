"""Keep the last satellite analysis summary separately from recommendation history."""

import sqlalchemy as sa
from alembic import op

revision = "0004_satellite_analysis"
down_revision = "0003_required_fields"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("plots", sa.Column("satellite_analysis", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("plots", "satellite_analysis")
