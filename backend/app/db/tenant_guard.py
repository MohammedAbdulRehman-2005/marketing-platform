import uuid
from typing import TypeVar

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.core.database import TenantContext
from app.db.models import ConnectionStatus, Destination, DestinationTask

ModelT = TypeVar("ModelT")


class TenantContextMissingError(RuntimeError):
    """Raised when a tenant-scoped repository query executes without an active org_id."""


def require_session_org_id(session: Session) -> uuid.UUID:
    org_id = session.info.get("org_id")
    if not isinstance(org_id, uuid.UUID):
        raise TenantContextMissingError(
            "Session lacks tenant org_id context; wrap access in tenant_scoped_session()"
        )
    return org_id


def tenant_select(session: Session, model: type[ModelT]) -> Select[tuple[ModelT]]:
    """Fail-closed application-layer query builder complementing PostgreSQL RLS."""
    org_id = require_session_org_id(session)
    return select(model).where(getattr(model, "org_id") == org_id)


def get_tenant_entity_or_none(
    session: Session, model: type[ModelT], entity_id: uuid.UUID
) -> ModelT | None:
    stmt = tenant_select(session, model).where(getattr(model, "id") == entity_id)
    return session.execute(stmt).scalar_one_or_none()


class InsufficientRoleError(PermissionError):
    """Raised when the current organization member lacks permission for an action."""


def disconnect_destination(
    session: Session,
    ctx: TenantContext,
    destination_id: uuid.UUID,
    *,
    pause_dependent_tasks: bool = True,
) -> Destination:
    """
    Enforces destination ownership & authorization lifecycle:
    - Only OWNER / ADMIN of the owning org may disconnect a destination.
    - Scrubs encrypted credentials, marks DISCONNECTED, and pauses dependent tasks.
    """
    if ctx.role not in ("OWNER", "ADMIN"):
        raise InsufficientRoleError("Only OWNER or ADMIN may manage destination authorizations")

    dest = get_tenant_entity_or_none(session, Destination, destination_id)
    if dest is None:
        raise LookupError(f"Destination {destination_id} not found in organization")

    dest.encrypted_credentials = None
    dest.status = ConnectionStatus.DISCONNECTED.value

    if pause_dependent_tasks:
        tasks = (
            session.execute(
                tenant_select(session, DestinationTask).where(
                    DestinationTask.destination_id == destination_id
                )
            )
            .scalars()
            .all()
        )
        for task in tasks:
            task.is_active = False

    return dest
