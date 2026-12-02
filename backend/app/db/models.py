import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.database import Base

# Cross-dialect JSON column (JSONB on PostgreSQL, JSON on SQLite for fast contract/unit tests)
JsonDict = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class OrgRole(StrEnum):
    OWNER = "OWNER"
    ADMIN = "ADMIN"
    EDITOR = "EDITOR"
    VIEWER = "VIEWER"


class ConnectionStatus(StrEnum):
    PENDING_AUTH = "PENDING_AUTH"
    ACTIVE = "ACTIVE"
    TOKEN_EXPIRED = "TOKEN_EXPIRED"
    REVOKED = "REVOKED"
    DISCONNECTED = "DISCONNECTED"
    ERROR = "ERROR"


class ReportType(StrEnum):
    ACCOUNT_DAILY = "account_daily"
    CAMPAIGN_DAILY = "campaign_daily"
    AD_GROUP_DAILY = "ad_group_daily"
    AD_DAILY = "ad_daily"


class AggregationBehavior(StrEnum):
    SUM = "sum"
    RATIO_FROM_COMPONENTS = "ratio_from_components"
    NON_ADDITIVE = "non_additive"


class IngestionRunStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    PARTIAL_FAILURE = "PARTIAL_FAILURE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class ExportRunStatus(StrEnum):
    QUEUED = "QUEUED"
    SCANNING_SHEET = "SCANNING_SHEET"
    WRITING_BATCHES = "WRITING_BATCHES"
    FORMATTING = "FORMATTING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class BatchCheckpointStatus(StrEnum):
    PENDING = "PENDING"
    IN_FLIGHT = "IN_FLIGHT"
    COMMITTED = "COMMITTED"
    FAILED = "FAILED"


class OutboxStatus(StrEnum):
    PENDING = "PENDING"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"


TENANT_RLS_TABLES: list[str] = [
    "org_memberships",
    "source_connections",
    "ad_accounts",
    "ad_campaigns",
    "ad_groups",
    "ads",
    "fact_ad_metrics",
    "pipelines",
    "destinations",
    "destination_tasks",
    "field_mappings",
    "ingestion_runs",
    "export_runs",
    "export_batch_checkpoints",
    "sync_logs",
    "audit_logs",
    "outbox_events",
]


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class OrgMembership(Base):
    __tablename__ = "org_memberships"
    __table_args__ = (UniqueConstraint("org_id", "user_id", name="uq_org_membership_org_user"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(32), default=OrgRole.VIEWER.value, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class SourceConnection(Base):
    __tablename__ = "source_connections"
    __table_args__ = (
        UniqueConstraint("id", "org_id", name="uq_source_connections_id_org"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    authorized_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    auth_type: Mapped[str] = mapped_column(String(50), nullable=False)
    configured_api_version: Mapped[str] = mapped_column(String(32), nullable=False)
    encrypted_credentials: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    encryption_key_version: Mapped[int] = mapped_column(SmallInteger, default=1, nullable=False)
    scopes_json: Mapped[list[str]] = mapped_column(JsonDict, default=list, nullable=False)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), default=ConnectionStatus.ACTIVE.value, nullable=False
    )
    last_validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class AdAccount(Base):
    __tablename__ = "ad_accounts"
    __table_args__ = (
        UniqueConstraint("id", "org_id", name="uq_ad_accounts_id_org"),
        UniqueConstraint(
            "org_id", "provider", "external_account_id", name="uq_ad_accounts_org_provider_ext"
        ),
        ForeignKeyConstraint(
            ["source_connection_id", "org_id"],
            ["source_connections.id", "source_connections.org_id"],
            name="fk_ad_accounts_source_conn_org",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    source_connection_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    external_account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    parent_manager_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    timezone: Mapped[str] = mapped_column(String(100), default="UTC", nullable=False)
    is_manager: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_selected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    provider_metadata: Mapped[dict[str, Any]] = mapped_column(JsonDict, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class AdCampaign(Base):
    __tablename__ = "ad_campaigns"
    __table_args__ = (
        UniqueConstraint("id", "org_id", name="uq_ad_campaigns_id_org"),
        UniqueConstraint(
            "ad_account_id", "external_campaign_id", name="uq_ad_campaigns_account_ext"
        ),
        ForeignKeyConstraint(
            ["ad_account_id", "org_id"],
            ["ad_accounts.id", "ad_accounts.org_id"],
            name="fk_ad_campaigns_account_org",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    ad_account_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    external_campaign_id: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(64), default="UNKNOWN", nullable=False)
    objective: Mapped[str | None] = mapped_column(String(128), nullable=True)
    raw_attributes: Mapped[dict[str, Any]] = mapped_column(JsonDict, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class AdGroup(Base):
    __tablename__ = "ad_groups"
    __table_args__ = (
        UniqueConstraint("id", "org_id", name="uq_ad_groups_id_org"),
        UniqueConstraint(
            "ad_account_id", "external_ad_group_id", name="uq_ad_groups_account_ext"
        ),
        ForeignKeyConstraint(
            ["ad_account_id", "org_id"],
            ["ad_accounts.id", "ad_accounts.org_id"],
            name="fk_ad_groups_account_org",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    ad_account_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    external_campaign_id: Mapped[str] = mapped_column(String(128), nullable=False)
    external_ad_group_id: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(64), default="UNKNOWN", nullable=False)
    raw_attributes: Mapped[dict[str, Any]] = mapped_column(JsonDict, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class Ad(Base):
    __tablename__ = "ads"
    __table_args__ = (
        UniqueConstraint("id", "org_id", name="uq_ads_id_org"),
        UniqueConstraint("ad_account_id", "external_ad_id", name="uq_ads_account_ext"),
        ForeignKeyConstraint(
            ["ad_account_id", "org_id"],
            ["ad_accounts.id", "ad_accounts.org_id"],
            name="fk_ads_account_org",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    ad_account_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    external_campaign_id: Mapped[str] = mapped_column(String(128), nullable=False)
    external_ad_group_id: Mapped[str] = mapped_column(String(128), nullable=False)
    external_ad_id: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(64), default="UNKNOWN", nullable=False)
    raw_attributes: Mapped[dict[str, Any]] = mapped_column(JsonDict, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class FieldCatalogEntry(Base):
    """Global catalog of common and provider-specific metrics/dimensions with aggregation rules."""

    __tablename__ = "field_catalog"
    __table_args__ = (
        UniqueConstraint("provider", "canonical_name", name="uq_field_catalog_provider_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)  # "common" or provider slug
    canonical_name: Mapped[str] = mapped_column(String(128), nullable=False)
    vendor_field_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    field_kind: Mapped[str] = mapped_column(String(32), nullable=False)  # metric | dimension
    data_type: Mapped[str] = mapped_column(String(32), nullable=False)
    aggregation_behavior: Mapped[str] = mapped_column(
        String(32), default=AggregationBehavior.SUM.value, nullable=False
    )
    numerator_field: Mapped[str | None] = mapped_column(String(128), nullable=True)
    denominator_field: Mapped[str | None] = mapped_column(String(128), nullable=True)
    scale_factor: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal("1"), nullable=False)
    is_currency_scoped: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    supported_report_types: Mapped[list[str]] = mapped_column(JsonDict, default=list, nullable=False)


class FactAdMetric(Base):
    """
    Unpartitioned central normalized fact table with strict per-report-type grain enforcement.

    Revisit declarative range partitioning only after measured volume (>50M rows) warrants it.
    """

    __tablename__ = "fact_ad_metrics"
    __table_args__ = (
        UniqueConstraint(
            "org_id", "ad_account_id", "grain_hash", name="uq_fact_ad_metrics_org_account_grain"
        ),
        ForeignKeyConstraint(
            ["ad_account_id", "org_id"],
            ["ad_accounts.id", "ad_accounts.org_id"],
            name="fk_fact_ad_metrics_account_org",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "("
            "(report_type = 'account_daily' AND external_campaign_id = '' AND external_ad_group_id = '' AND external_ad_id = '') OR "
            "(report_type = 'campaign_daily' AND external_campaign_id <> '' AND external_ad_group_id = '' AND external_ad_id = '') OR "
            "(report_type = 'ad_group_daily' AND external_campaign_id <> '' AND external_ad_group_id <> '' AND external_ad_id = '') OR "
            "(report_type = 'ad_daily' AND external_campaign_id <> '' AND external_ad_group_id <> '' AND external_ad_id <> '')"
            ")",
            name="ck_fact_ad_metrics_exact_report_grain",
        ),
        Index(
            "ix_fact_ad_metrics_lookup",
            "org_id",
            "ad_account_id",
            "report_type",
            "report_date",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    ad_account_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    report_type: Mapped[str] = mapped_column(String(32), nullable=False)
    report_date: Mapped[date] = mapped_column(Date, nullable=False)

    # Exact entity grain identifiers (unused levels MUST be '')
    external_account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    external_campaign_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    external_ad_group_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    external_ad_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)

    # Breakdown & Attribution Grain
    breakdown_key: Mapped[str] = mapped_column(String(512), default="none", nullable=False)
    attribution_window: Mapped[str] = mapped_column(
        String(100), default="account_default", nullable=False
    )
    grain_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    # Denormalized display dimensions + Currency context
    account_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    account_name: Mapped[str] = mapped_column(String(255), nullable=False)
    campaign_name: Mapped[str | None] = mapped_column(String(500), nullable=True)
    ad_group_name: Mapped[str | None] = mapped_column(String(500), nullable=True)
    ad_name: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # Common Additive Typed Metrics
    impressions: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    clicks: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    link_clicks: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    spend: Mapped[Decimal] = mapped_column(Numeric(20, 6), default=Decimal("0"), nullable=False)
    conversions: Mapped[Decimal] = mapped_column(
        Numeric(20, 6), default=Decimal("0"), nullable=False
    )
    conversion_value: Mapped[Decimal] = mapped_column(
        Numeric(20, 6), default=Decimal("0"), nullable=False
    )

    # Non-Additive Typed Metrics (NEVER summed across dates/entities by query builder)
    reach: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    frequency: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)

    # Provider-Specific Preserved Dimensions & Metrics
    provider_dimensions: Mapped[dict[str, Any]] = mapped_column(JsonDict, default=dict, nullable=False)
    provider_metrics: Mapped[dict[str, Any]] = mapped_column(JsonDict, default=dict, nullable=False)

    last_ingestion_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class Pipeline(Base):
    __tablename__ = "pipelines"
    __table_args__ = (
        UniqueConstraint("id", "org_id", name="uq_pipelines_id_org"),
        ForeignKeyConstraint(
            ["ad_account_id", "org_id"],
            ["ad_accounts.id", "ad_accounts.org_id"],
            name="fk_pipelines_account_org",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    ad_account_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    report_type: Mapped[str] = mapped_column(String(32), nullable=False)
    selected_metrics: Mapped[list[str]] = mapped_column(JsonDict, default=list, nullable=False)
    selected_dimensions: Mapped[list[str]] = mapped_column(JsonDict, default=list, nullable=False)
    filters_json: Mapped[list[dict[str, Any]]] = mapped_column(JsonDict, default=list, nullable=False)
    attribution_window: Mapped[str] = mapped_column(
        String(100), default="account_default", nullable=False
    )
    lookback_days: Mapped[int] = mapped_column(SmallInteger, default=7, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Destination(Base):
    """Organization-owned destination connection with explicit authorization lifecycle."""

    __tablename__ = "destinations"
    __table_args__ = (UniqueConstraint("id", "org_id", name="uq_destinations_id_org"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    authorized_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    destination_type: Mapped[str] = mapped_column(String(50), default="google_sheets", nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    external_account_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    encrypted_credentials: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    encryption_key_version: Mapped[int] = mapped_column(SmallInteger, default=1, nullable=False)
    scopes_json: Mapped[list[str]] = mapped_column(JsonDict, default=list, nullable=False)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), default=ConnectionStatus.ACTIVE.value, nullable=False
    )
    disconnected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class DestinationTask(Base):
    __tablename__ = "destination_tasks"
    __table_args__ = (
        UniqueConstraint("id", "org_id", name="uq_destination_tasks_id_org"),
        UniqueConstraint(
            "spreadsheet_id",
            "worksheet_name",
            name="uq_destination_tasks_sheet_tab",
        ),
        ForeignKeyConstraint(
            ["pipeline_id", "org_id"],
            ["pipelines.id", "pipelines.org_id"],
            name="fk_dest_tasks_pipeline_org",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["destination_id", "org_id"],
            ["destinations.id", "destinations.org_id"],
            name="fk_dest_tasks_destination_org",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    pipeline_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    destination_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(200), nullable=False)
    worksheet_name: Mapped[str] = mapped_column(String(200), nullable=False)
    worksheet_gid: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    write_mode: Mapped[str] = mapped_column(String(32), default="UPSERT", nullable=False)
    hide_internal_key_column: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    schema_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class FieldMapping(Base):
    __tablename__ = "field_mappings"
    __table_args__ = (
        UniqueConstraint(
            "destination_task_id", "column_index", name="uq_field_mappings_task_col_idx"
        ),
        ForeignKeyConstraint(
            ["destination_task_id", "org_id"],
            ["destination_tasks.id", "destination_tasks.org_id"],
            name="fk_field_mappings_task_org",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    destination_task_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    source_field_name: Mapped[str] = mapped_column(String(128), nullable=False)
    target_column_header: Mapped[str] = mapped_column(String(200), nullable=False)
    column_index: Mapped[int] = mapped_column(SmallInteger, nullable=False)  # >= 1 (Col 0 is _fliphq_row_key)
    format_type: Mapped[str] = mapped_column(String(32), default="TEXT", nullable=False)


class IngestionRun(Base):
    """Decoupled source-to-PostgreSQL execution state."""

    __tablename__ = "ingestion_runs"
    __table_args__ = (
        UniqueConstraint("id", "org_id", name="uq_ingestion_runs_id_org"),
        UniqueConstraint("idempotency_key", name="uq_ingestion_runs_idempotency"),
        ForeignKeyConstraint(
            ["pipeline_id", "org_id"],
            ["pipelines.id", "pipelines.org_id"],
            name="fk_ingestion_runs_pipeline_org",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    pipeline_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    trigger_type: Mapped[str] = mapped_column(String(32), default="MANUAL", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    date_from: Mapped[date] = mapped_column(Date, nullable=False)
    date_to: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default=IngestionRunStatus.QUEUED.value, nullable=False
    )
    rows_extracted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_upserted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_quarantined: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chunks_checkpoint: Mapped[dict[str, Any]] = mapped_column(JsonDict, default=dict, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ExportRun(Base):
    """Decoupled PostgreSQL-to-Destination execution state (retryable without re-ingestion)."""

    __tablename__ = "export_runs"
    __table_args__ = (
        UniqueConstraint("id", "org_id", name="uq_export_runs_id_org"),
        UniqueConstraint("idempotency_key", name="uq_export_runs_idempotency"),
        ForeignKeyConstraint(
            ["destination_task_id", "org_id"],
            ["destination_tasks.id", "destination_tasks.org_id"],
            name="fk_export_runs_task_org",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["ingestion_run_id", "org_id"],
            ["ingestion_runs.id", "ingestion_runs.org_id"],
            name="fk_export_runs_ingestion_org",
            ondelete="SET NULL",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    destination_task_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    ingestion_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    date_from: Mapped[date] = mapped_column(Date, nullable=False)
    date_to: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default=ExportRunStatus.QUEUED.value, nullable=False
    )
    sheet_total_cells_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rows_source_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_unchanged_skipped: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_updated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_appended: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicate_keys_warned: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ExportBatchCheckpoint(Base):
    """Persists batch-level Google Sheets progress for crash-safe export retries."""

    __tablename__ = "export_batch_checkpoints"
    __table_args__ = (
        UniqueConstraint("export_run_id", "batch_seq", name="uq_export_batch_seq"),
        ForeignKeyConstraint(
            ["export_run_id", "org_id"],
            ["export_runs.id", "export_runs.org_id"],
            name="fk_export_checkpoints_run_org",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    export_run_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    batch_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    operation: Mapped[str] = mapped_column(String(32), nullable=False)  # UPDATE | APPEND | FORMAT
    target_range: Mapped[str | None] = mapped_column(String(255), nullable=True)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    first_row_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_row_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payload_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default=BatchCheckpointStatus.PENDING.value, nullable=False
    )
    attempt_count: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SyncLog(Base):
    __tablename__ = "sync_logs"

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    ingestion_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    export_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    level: Mapped[str] = mapped_column(String(16), nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    context_json: Mapped[dict[str, Any]] = mapped_column(JsonDict, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JsonDict, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class OutboxEvent(Base):
    """Transactional Outbox guaranteeing durable job publication after DB commit."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_outbox_idempotency_key"),
        Index("ix_outbox_pending_poll", "status", "available_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    topic: Mapped[str] = mapped_column(String(100), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(128), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JsonDict, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default=OutboxStatus.PENDING.value, nullable=False
    )
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
