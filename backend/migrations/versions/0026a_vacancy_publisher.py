"""Record the first observed vacancy publisher.

Revision ID: 0026a
Revises: 0026
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026a"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("vacancies", sa.Column("published_by", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_vacancies_published_by_users"),
        "vacancies",
        "users",
        ["published_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_vacancies_published_by_users"), "vacancies", type_="foreignkey")
    op.drop_column("vacancies", "published_by")
