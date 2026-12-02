from collections.abc import AsyncIterator
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Protocol
import uuid

from pydantic import BaseModel, Field

from app.db.models import AggregationBehavior, ReportType


class VerificationStage(StrEnum):
    DOCUMENTED_UNVERIFIED = "documented_unverified"
    CONTRACT_TESTED = "contract_tested"
    LIVE_ACCOUNT_VERIFIED = "live_account_verified"


class AuthMechanism(StrEnum):
    OAUTH2 = "oauth2"
    OAUTH2_WITH_DEVELOPER_TOKEN = "oauth2_with_developer_token"
    API_KEY = "api_key"


class PaginationMechanism(StrEnum):
    CURSOR = "cursor"
    STREAM = "stream"
    OFFSET = "offset"
    SINGLE_WINDOW_UNPAGINATED = "single_window_unpaginated"


class ErrorCategory(StrEnum):
    AUTH_REVOKED = "auth_revoked"
    PERMISSION_DENIED = "permission_denied"
    RATE_LIMITED = "rate_limited"
    INVALID_QUERY = "invalid_query"
    TRANSIENT_UPSTREAM = "transient_upstream"
    UNKNOWN_FATAL = "unknown_fatal"


class CredentialPayload(BaseModel):
    auth_mechanism: AuthMechanism
    access_token: str | None = None
    refresh_token: str | None = None
    api_key: str | None = None
    expires_at: datetime | None = None
    scopes: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ConnectionHealth(BaseModel):
    is_valid: bool
    external_actor_id: str | None = None
    detail: str | None = None


class DiscoveredAdAccount(BaseModel):
    external_account_id: str
    name: str
    currency: str
    timezone: str = "UTC"
    parent_manager_id: str | None = None
    is_manager: bool = False
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class CatalogFieldSpec(BaseModel):
    provider: str
    canonical_name: str
    vendor_field_name: str
    display_name: str
    field_kind: str  # "metric" | "dimension"
    data_type: str
    aggregation_behavior: AggregationBehavior
    numerator_field: str | None = None
    denominator_field: str | None = None
    is_currency_scoped: bool = False
    supported_report_types: list[ReportType]


class ProviderCapabilities(BaseModel):
    provider: str
    configured_api_version: str
    verification_stage: VerificationStage
    official_docs_urls: list[str]
    auth_mechanisms: list[AuthMechanism]
    supports_refresh_token: bool
    supports_account_discovery: bool
    supported_report_types: list[ReportType]
    supported_breakdowns_by_report: dict[ReportType, list[str]]
    incompatible_field_pairs: list[tuple[str, str]] = Field(default_factory=list)
    max_days_per_request: int = 30
    pagination_mechanism: PaginationMechanism


class CompatibilityResult(BaseModel):
    is_compatible: bool
    violations: list[str] = Field(default_factory=list)


class VendorExtractionQuery(BaseModel):
    external_account_id: str
    parent_manager_id: str | None = None
    report_type: ReportType
    metrics: list[str]
    dimensions: list[str]
    date_from: date
    date_to: date
    attribution_window: str = "account_default"
    cursor: str | None = None
    page_size: int = 1000


class RawExtractionPage(BaseModel):
    provider: str
    api_version: str
    records: list[dict[str, Any]]
    next_cursor: str | None = None
    has_more: bool = False
    rate_limit_headers: dict[str, str] = Field(default_factory=dict)


class NormalizationContext(BaseModel):
    org_id: uuid.UUID
    ad_account_id: uuid.UUID
    provider: str
    external_account_id: str
    account_name: str
    account_currency: str
    report_type: ReportType
    requested_breakdowns: list[str] = Field(default_factory=list)
    attribution_window: str = "account_default"


class NormalizedMetricRecord(BaseModel):
    org_id: uuid.UUID
    ad_account_id: uuid.UUID
    provider: str
    report_type: ReportType
    report_date: date
    external_account_id: str
    external_campaign_id: str = ""
    external_ad_group_id: str = ""
    external_ad_id: str = ""
    breakdown_key: str = "none"
    attribution_window: str = "account_default"
    grain_hash: str
    account_currency: str
    account_name: str
    campaign_name: str | None = None
    ad_group_name: str | None = None
    ad_name: str | None = None
    impressions: int = 0
    clicks: int = 0
    link_clicks: int | None = None
    spend: Decimal = Decimal("0")
    conversions: Decimal = Decimal("0")
    conversion_value: Decimal = Decimal("0")
    reach: int | None = None
    frequency: Decimal | None = None
    provider_dimensions: dict[str, Any] = Field(default_factory=dict)
    provider_metrics: dict[str, Any] = Field(default_factory=dict)


class QuarantinedRecord(BaseModel):
    raw_record: dict[str, Any]
    reason: str


class NormalizationBatchResult(BaseModel):
    valid_records: list[NormalizedMetricRecord] = Field(default_factory=list)
    quarantined_records: list[QuarantinedRecord] = Field(default_factory=list)


class ClassifiedConnectorError(BaseModel):
    category: ErrorCategory
    is_retryable: bool
    retry_after_seconds: int | None = None
    invalidates_credentials: bool = False
    vendor_error_code: str | None = None
    message: str


# --- Six Strictly Separated Single-Responsibility Connector Protocols ---


class ConnectorAuthProvider(Protocol):
    def build_oauth_authorize_url(self, state: str, redirect_uri: str) -> str: ...
    async def exchange_oauth_code(self, code: str, redirect_uri: str) -> CredentialPayload: ...
    async def refresh_credentials(self, creds: CredentialPayload) -> CredentialPayload: ...
    async def validate_credentials(self, creds: CredentialPayload) -> ConnectionHealth: ...


class AccountDiscoveryService(Protocol):
    async def list_accessible_accounts(
        self, creds: CredentialPayload
    ) -> list[DiscoveredAdAccount]: ...


class FieldCatalogProvider(Protocol):
    def get_capabilities(self) -> ProviderCapabilities: ...
    async def list_available_fields(
        self, creds: CredentialPayload | None = None, external_account_id: str | None = None
    ) -> list[CatalogFieldSpec]: ...
    def validate_query_compatibility(
        self, report_type: ReportType, metrics: list[str], dimensions: list[str]
    ) -> CompatibilityResult: ...


class ReportExtractor(Protocol):
    def extract_pages(
        self, creds: CredentialPayload, query: VendorExtractionQuery
    ) -> AsyncIterator[RawExtractionPage]: ...


class RecordNormalizer(Protocol):
    """Pure transformation contract: MUST NOT depend on HTTP clients, OAuth, or DB sessions."""

    def normalize_page(
        self, raw_page: RawExtractionPage, ctx: NormalizationContext
    ) -> NormalizationBatchResult: ...


class ConnectorErrorClassifier(Protocol):
    def classify(self, exc: Exception) -> ClassifiedConnectorError: ...


def validate_capabilities_compatibility(
    capabilities: ProviderCapabilities,
    report_type: ReportType,
    metrics: list[str],
    dimensions: list[str],
) -> CompatibilityResult:
    violations: list[str] = []
    if report_type not in capabilities.supported_report_types:
        violations.append(
            f"Report type '{report_type.value}' is not supported by {capabilities.provider}"
        )

    allowed_breakdowns = set(capabilities.supported_breakdowns_by_report.get(report_type, []))
    core_entity_dims = {
        "report_date",
        "account_id",
        "account_name",
        "campaign_id",
        "campaign_name",
        "ad_group_id",
        "ad_group_name",
        "ad_id",
        "ad_name",
    }
    for dim in dimensions:
        if dim not in core_entity_dims and dim not in allowed_breakdowns:
            violations.append(
                f"Breakdown dimension '{dim}' is not supported at '{report_type.value}' for {capabilities.provider}"
            )

    selected_all = set(metrics) | set(dimensions)
    for left, right in capabilities.incompatible_field_pairs:
        if left in selected_all and right in selected_all:
            violations.append(
                f"Fields '{left}' and '{right}' cannot be queried together on {capabilities.provider}"
            )

    return CompatibilityResult(is_compatible=len(violations) == 0, violations=violations)
