"""Initial unpartitioned schema, composite org FKs, RLS policies, and outbox.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-03
"""

from alembic import op

from app.core.database import Base, build_postgresql_rls_statements
from app.db.models import TENANT_RLS_TABLES

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)

    if bind.dialect.name == "postgresql":
        for stmt in build_postgresql_rls_statements(TENANT_RLS_TABLES):
            op.execute(stmt)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table in reversed(TENANT_RLS_TABLES):
            op.execute(f"DROP POLICY IF EXISTS {table}_tenant_isolation ON {table};")
    Base.metadata.drop_all(bind=bind)
