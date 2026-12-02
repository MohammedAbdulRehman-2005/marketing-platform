from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import OutboxEvent, OutboxStatus


class BrokerPublisher(Protocol):
    def publish_task(
        self, topic: str, payload: dict[str, Any], idempotency_key: str
    ) -> None: ...


class TransactionalOutboxService:
    """
    Implements the Transactional Outbox pattern so ingestion and export jobs
    are committed atomically with database state changes and never lost on broker failure.
    """

    MAX_ATTEMPTS = 8

    @staticmethod
    def enqueue_in_transaction(
        session: Session,
        *,
        org_id: Any,
        topic: str,
        aggregate_type: str,
        aggregate_id: str,
        idempotency_key: str,
        payload: dict[str, Any],
    ) -> OutboxEvent:
        event = OutboxEvent(
            org_id=org_id,
            topic=topic,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            idempotency_key=idempotency_key,
            payload_json=payload,
            status=OutboxStatus.PENDING.value,
        )
        session.add(event)
        return event

    @classmethod
    def relay_pending_batch(
        cls,
        session: Session,
        publisher: BrokerPublisher,
        *,
        batch_size: int = 50,
    ) -> int:
        now = datetime.now(timezone.utc)
        stmt = (
            select(OutboxEvent)
            .where(
                OutboxEvent.status == OutboxStatus.PENDING.value,
                OutboxEvent.available_at <= now,
            )
            .order_by(OutboxEvent.id.asc())
            .limit(batch_size)
        )
        if session.bind is not None and session.bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)

        events = session.execute(stmt).scalars().all()
        published_count = 0

        for ev in events:
            ev.attempts += 1
            try:
                publisher.publish_task(
                    topic=ev.topic,
                    payload=ev.payload_json,
                    idempotency_key=ev.idempotency_key,
                )
                ev.status = OutboxStatus.PUBLISHED.value
                ev.published_at = now
                ev.last_error = None
                published_count += 1
            except Exception as exc:  # noqa: BLE001
                ev.last_error = str(exc)[:1000]
                if ev.attempts >= cls.MAX_ATTEMPTS:
                    ev.status = OutboxStatus.FAILED.value
                else:
                    backoff_secs = min(300, 2 ** ev.attempts)
                    ev.available_at = now + timedelta(seconds=backoff_secs)

        return published_count
