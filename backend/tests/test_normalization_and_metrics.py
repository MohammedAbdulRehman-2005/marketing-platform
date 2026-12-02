from decimal import Decimal
import uuid

import pytest

from app.db.models import ReportType
from app.modules.catalog.metrics import (
    MixedCurrencyAggregationError,
    NonAdditiveMetricAggregationError,
    aggregate_metric_group,
)
from app.modules.connectors.contracts import (
    NormalizationContext,
    RawExtractionPage,
    validate_capabilities_compatibility,
)
from app.modules.connectors.registry import build_documented_provider_registry
from app.core.config import Settings
from app.modules.normalization.engine import (
    GoogleAdsRecordNormalizer,
    MetaAdsRecordNormalizer,
)


def test_meta_ads_normalizer_is_client_independent_and_quarantines_bad_rows() -> None:
    ctx = NormalizationContext(
        org_id=uuid.uuid4(),
        ad_account_id=uuid.uuid4(),
        provider="meta_ads",
        external_account_id="act_109283",
        account_name="FlipHQ Growth",
        account_currency="usd",
        report_type=ReportType.CAMPAIGN_DAILY,
        requested_breakdowns=["publisher_platform"],
        attribution_window="7d_click_1d_view",
    )
    page = RawExtractionPage(
        provider="meta_ads",
        api_version="v27.0",
        records=[
            {
                "date_start": "2026-11-30",
                "campaign_id": "120210001",
                "campaign_name": "BFCM Prospecting",
                "publisher_platform": "instagram",
                "impressions": "10000",
                "clicks": "250",
                "inline_link_clicks": "200",
                "spend": "125.50",
                "reach": "8400",
                "actions": [{"action_type": "purchase", "value": "5"}],
                "action_values": [{"action_type": "purchase", "value": "499.95"}],
            },
            {
                # Missing campaign_id for campaign_daily -> quarantined without failing valid rows
                "date_start": "2026-11-30",
                "impressions": "50",
            },
        ],
    )

    result = MetaAdsRecordNormalizer().normalize_page(page, ctx)
    assert len(result.valid_records) == 1
    assert len(result.quarantined_records) == 1

    rec = result.valid_records[0]
    assert rec.account_currency == "USD"
    assert rec.external_campaign_id == "120210001"
    assert rec.external_ad_group_id == ""
    assert rec.breakdown_key == "publisher_platform=instagram"
    assert rec.spend == Decimal("125.500000")
    assert rec.conversions == Decimal("5.000000")
    assert rec.conversion_value == Decimal("499.950000")
    assert rec.reach == 8400


def test_google_ads_normalizer_converts_cost_micros_and_computes_ratio_rollups() -> None:
    org_id, acc_id = uuid.uuid4(), uuid.uuid4()
    ctx = NormalizationContext(
        org_id=org_id,
        ad_account_id=acc_id,
        provider="google_ads",
        external_account_id="4918273645",
        account_name="FlipHQ Search",
        account_currency="USD",
        report_type=ReportType.CAMPAIGN_DAILY,
        requested_breakdowns=["device"],
    )
    page = RawExtractionPage(
        provider="google_ads",
        api_version="v26",
        records=[
            {
                "segments": {"date": "2026-11-29", "device": "MOBILE"},
                "campaign": {"id": "208471", "name": "Brand Exact"},
                "metrics": {
                    "impressions": "1000",
                    "clicks": "100",
                    "costMicros": "50000000",  # $50.00
                    "conversions": "4.0",
                    "conversionsValue": "200.0",
                    "searchImpressionShare": "0.85",
                },
            },
            {
                "segments": {"date": "2026-11-30", "device": "MOBILE"},
                "campaign": {"id": "208471", "name": "Brand Exact"},
                "metrics": {
                    "impressions": "3000",
                    "clicks": "100",
                    "costMicros": "150000000",  # $150.00
                    "conversions": "6.0",
                    "conversionsValue": "400.0",
                    "searchImpressionShare": "0.75",
                },
            },
        ],
    )

    batch = GoogleAdsRecordNormalizer().normalize_page(page, ctx)
    assert len(batch.valid_records) == 2
    assert batch.valid_records[0].spend == Decimal("50.000000")
    assert batch.valid_records[1].spend == Decimal("150.000000")

    # Rollup recomputes CTR = (100+100)/(1000+3000) = 0.050000 (NOT average of 0.10 and 0.0333 = 0.0666!)
    rolled = aggregate_metric_group(
        batch.valid_records, ["impressions", "clicks", "spend", "ctr", "cpc", "roas"]
    )
    assert rolled["impressions"] == 4000
    assert rolled["spend"] == Decimal("200.000000")
    assert rolled["ctr"] == Decimal("0.050000")
    assert rolled["cpc"] == Decimal("1.000000")
    assert rolled["roas"] == Decimal("3.000000")

    # Non-additive metric (`search_impression_share`) MUST be blocked across >1 row
    with pytest.raises(NonAdditiveMetricAggregationError):
        aggregate_metric_group(batch.valid_records, ["impressions", "search_impression_share"])

    # Mixed-currency spend rollup MUST be blocked
    eur_row = batch.valid_records[1].model_copy(update={"account_currency": "EUR"})
    with pytest.raises(MixedCurrencyAggregationError):
        aggregate_metric_group([batch.valid_records[0], eur_row], ["spend"])


def test_provider_field_compatibility_blocks_prohibited_combinations() -> None:
    registry = build_documented_provider_registry(Settings())
    meta_caps = registry["meta_ads"]

    invalid = validate_capabilities_compatibility(
        meta_caps,
        ReportType.CAMPAIGN_DAILY,
        metrics=["impressions", "spend"],
        dimensions=["report_date", "country", "publisher_platform"],
    )
    assert invalid.is_compatible is False
    assert any("country" in v and "publisher_platform" in v for v in invalid.violations)
