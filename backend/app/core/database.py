import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """Declarative base for all FlipHQ SQLAlchemy 2.0 models."""


@dataclass(frozen=True)
class TenantContext:
    org_id: uuid.UUID
    actor_user_id: uuid.UUID | None = None
    role: str = "VIEWER"


def create_db_engine(database_url: str, *, echo: bool = False) -> Engine:
    engine = create_engine(database_url, echo=echo, pool_pre_ping=True, future=True)

    if engine.dialect.name == "sqlite":
        # Ensure composite (id, org_id) foreign keys are strictly enforced in SQLite test runs too.
        @event.listens_for(engine, "connect")
        def _enable_sqlite_fk(dbapi_connection: object, _connection_record: object) -> None:
            cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


@contextmanager
def tenant_scoped_session(
    session_factory: sessionmaker[Session],
    tenant: TenantContext,
) -> Iterator[Session]:
    """
    Opens a transactional DB session and binds `app.current_org_id` locally to the transaction.

    On PostgreSQL (`fliphq_app` role with FORCE ROW LEVEL SECURITY), `set_config(..., true)`
    scopes tenant visibility strictly to the current transaction and automatically resets on
    commit/rollback so pooled connections can never leak tenant context across requests.
    """
    session = session_factory()
    session.info["org_id"] = tenant.org_id
    session.info["tenant_context"] = tenant
    try:
        if session.bind is not None and session.bind.dialect.name == "postgresql":
            session.execute(
                text("SELECT set_config('app.current_org_id', :org_id, true)"),
                {"org_id": str(tenant.org_id)},
            )
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def build_postgresql_rls_statements(table_names: list[str]) -> list[str]:
    """Generate fail-closed PostgreSQL Row-Level Security DDL for every tenant-owned table."""
    statements: list[str] = []
    for table in table_names:
        statements.extend(
            [
                f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;",
                f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;",
                f"DROP POLICY IF EXISTS {table}_tenant_isolation ON {table};",
                (
                    f"CREATE POLICY {table}_tenant_isolation ON {table} "
                    f"USING (org_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid) "
                    f"WITH CHECK (org_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid);"
                ),
            ]
        )
    return statements
