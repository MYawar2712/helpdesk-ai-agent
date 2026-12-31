"""Link user accounts to customer records and make their emails unique."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "005_user_customer_link"
down_revision: str | None = "004_day9_approvals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add ``users.customer_id`` and a unique email index."""

    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("customer_id", sa.String(length=36), nullable=True))
        batch.create_foreign_key(
            "fk_users_customer_id",
            "customers",
            ["customer_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("ix_users_customer_id", ["customer_id"])
        batch.drop_index("ix_users_email")
        batch.create_index("ix_users_email", ["email"], unique=True)


def downgrade() -> None:
    """Undo both changes."""

    with op.batch_alter_table("users") as batch:
        batch.drop_index("ix_users_email")
        batch.create_index("ix_users_email", ["email"], unique=False)
        batch.drop_index("ix_users_customer_id")
        batch.drop_constraint("fk_users_customer_id", type_="foreignkey")
        batch.drop_column("customer_id")
