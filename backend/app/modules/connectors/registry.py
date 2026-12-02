from app.core.config import Settings
from app.db.models import ReportType
from app.modules.connectors.contracts import (
    AuthMechanism,
    PaginationMechanism,
    ProviderCapabilities,
    VerificationStage,
)


def build_documented_provider_registry(settings: Settings) -> dict[str, ProviderCapabilities]:
    """
    Returns documented capabilities for all 4 in-scope ad providers with configurable API versions.
    All providers start at DOCUMENTED_UNVERIFIED until proven against live accounts in Slice 1+.
    """
    all_levels = [
        ReportType.ACCOUNT_DAILY,
        ReportType.CAMPAIGN_DAILY,
        ReportType.AD_GROUP_DAILY,
        ReportType.AD_DAILY,
    ]
    return {
        "meta_ads": ProviderCapabilities(
            provider="meta_ads",
            configured_api_version=settings.meta_graph_api_version,
            verification_stage=VerificationStage.DOCUMENTED_UNVERIFIED,
            official_docs_urls=[
                "https://developers.facebook.com/docs/marketing-api",
                "https://developers.facebook.com/docs/marketing-api/insights",
                "https://developers.facebook.com/docs/marketing-api/reference/ad-account",
                "https://developers.facebook.com/docs/permissions",
            ],
            auth_mechanisms=[AuthMechanism.OAUTH2],
            supports_refresh_token=False,  # Uses 60-day fb_exchange_token or System User token
            supports_account_discovery=True,
            supported_report_types=all_levels,
            supported_breakdowns_by_report={
                level: ["publisher_platform", "platform_position", "device_platform", "country", "age", "gender"]
                for level in all_levels
            },
            incompatible_field_pairs=[
                ("country", "publisher_platform"),
                ("age", "device_platform"),
            ],
            max_days_per_request=30,
            pagination_mechanism=PaginationMechanism.CURSOR,
        ),
        "google_ads": ProviderCapabilities(
            provider="google_ads",
            configured_api_version=settings.google_ads_api_version,
            verification_stage=VerificationStage.DOCUMENTED_UNVERIFIED,
            official_docs_urls=[
                "https://developers.google.com/google-ads/api/docs/start",
                "https://developers.google.com/google-ads/api/docs/concepts/auth_http_headers",
                "https://developers.google.com/google-ads/api/docs/account-management/list-accessible-customers",
                "https://developers.google.com/google-ads/api/docs/reporting/streams",
            ],
            auth_mechanisms=[AuthMechanism.OAUTH2_WITH_DEVELOPER_TOKEN],
            supports_refresh_token=True,
            supports_account_discovery=True,
            supported_report_types=all_levels,
            supported_breakdowns_by_report={
                ReportType.ACCOUNT_DAILY: ["device", "ad_network_type"],
                ReportType.CAMPAIGN_DAILY: ["device", "ad_network_type"],
                ReportType.AD_GROUP_DAILY: ["device", "ad_network_type"],
                ReportType.AD_DAILY: ["device", "ad_network_type"],
            },
            incompatible_field_pairs=[
                ("search_impression_share", "ad_network_type"),
            ],
            max_days_per_request=30,
            pagination_mechanism=PaginationMechanism.STREAM,
        ),
        "linkedin_ads": ProviderCapabilities(
            provider="linkedin_ads",
            configured_api_version=settings.linkedin_api_version,
            verification_stage=VerificationStage.DOCUMENTED_UNVERIFIED,
            official_docs_urls=[
                "https://learn.microsoft.com/en-us/linkedin/marketing/ads/overview",
                "https://learn.microsoft.com/en-us/linkedin/marketing/versioning",
                "https://learn.microsoft.com/en-us/linkedin/marketing/integrations/ads/account-structure/create-and-manage-account",
                "https://learn.microsoft.com/en-us/linkedin/marketing/integrations/ads-reporting/ads-reporting",
            ],
            auth_mechanisms=[AuthMechanism.OAUTH2],
            supports_refresh_token=True,
            supports_account_discovery=True,
            supported_report_types=all_levels,
            supported_breakdowns_by_report={
                level: ["member_country"] for level in all_levels
            },
            incompatible_field_pairs=[],
            max_days_per_request=30,
            pagination_mechanism=PaginationMechanism.OFFSET,
        ),
        "openai_ads": ProviderCapabilities(
            provider="openai_ads",
            configured_api_version=settings.openai_ads_api_version,
            verification_stage=VerificationStage.DOCUMENTED_UNVERIFIED,
            official_docs_urls=[
                "https://developers.openai.com/",
            ],
            auth_mechanisms=[AuthMechanism.API_KEY],
            supports_refresh_token=False,
            supports_account_discovery=False,  # Advertiser API key is scoped to one ad account
            supported_report_types=all_levels,
            supported_breakdowns_by_report={level: [] for level in all_levels},
            incompatible_field_pairs=[],
            max_days_per_request=30,  # Insights returns one UTC report per window without pagination
            pagination_mechanism=PaginationMechanism.SINGLE_WINDOW_UNPAGINATED,
        ),
    }
