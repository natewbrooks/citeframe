"""Mark the curated samples shown in the workspace panel."""

import sqlalchemy as sa
from alembic import op

revision = "0005_document_is_listed"
down_revision = "0004_chat_provenance"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "documents",
        sa.Column("is_listed", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade():
    op.drop_column("documents", "is_listed")
