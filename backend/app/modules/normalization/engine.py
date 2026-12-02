import hashlib
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
import uuid

from app.db.models import ReportType
from app.modules.connectors.contracts import (
    NormalizationBatchResult,
    NormalizationContext,
    NormalizedMetricRecord,
    QuarantinedRecord,
    RawExtractionPage,
)

MICRO_DIVISOR = Decimal("1000000")
MONEY_QUANT = Decimal("0.000001")


def compute_breakdown_key(breakdowns: dict[str, Any]) -> str:
    """Deterministic canonical string for breakdown dimensions ('none' when empty)."""
    cleaned = {
        str(k).strip(): str(v).strip()
        for k, v in breakdowns.items()
        if v is not None and str(v).strip() != ""
    }
    if not cleaned:
        return "none"
    return "|".join(f"{k}={cleaned[k]}" for k in sorted(cleaned.keys()))


def enforce_report_grain_ids(
    report_type: ReportType,
    campaign_id: str | None,
    ad_group_id: str | None,
    ad_id: str | None,
) -> tuple[str, str, str]:
    """
    Guarantees exact entity identifier presence per report_type and forces unused levels to ''.
    Raises ValueError if required grain IDs are missing.
    """
    c_id = (campaign_id or "").strip()
    ag_id = (ad_group_id or "").strip()
    a_id = (ad_id or "").strip()

    if report_type == ReportType.ACCOUNT_DAILY:
        return ("", "", "")
    if report_type == ReportType.CAMPAIGN_DAILY:
        if not c_id:
            raise ValueError("campaign_daily record missing external_campaign_id")
        return (c_id, "", "")
    if report_type == ReportType.AD_GROUP_DAILY:
        if not c_id or not ag_id:
            raise ValueError("ad_group_daily record missing campaign_id or ad_group_id")
        return (c_id, ag_id, "")
    if report_type == ReportType.AD_DAILY:
        if not c_id or not ag_id or not a_id:
            raise ValueError("ad_daily record missing campaign_id, ad_group_id, or ad_id")
        return (c_id, ag_id, a_id)
    raise ValueError(f"Unsupported report_type: {report_type}")


def compute_grain_hash(
    *,
    org_id: uuid.UUID,
    provider: str,
    ad_account_id: uuid.UUID,
    report_type: ReportType,
    report_date: date,
    external_campaign_id: str,
    external_ad_group_id: str,
    external_ad_id: str,
    breakdown_key: str,
    attribution_window: str,
) -> str:
    canonical = (
        f"v1|{org_id}|{provider}|{ad_account_id}|{report_type.value}|"
        f"{report_date.isoformat()}|{external_campaign_id}|{external_ad_group_id}|"
        f"{external_ad_id}|{breakdown_key}|{attribution_window}"
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_decimal(val: Any, default: Decimal = Decimal("0")) -> Decimal:
    if val is None or val == "":
        return default
    try:
        return Decimal(str(val)).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid decimal value: {val!r}") from exc


def _parse_int(val: Any, default: int = 0) -> int:
    if val is None or val == "":
        return default
    return int(val)


class MetaAdsRecordNormalizer:
    """Pure normalizer for Meta Marketing API Insights records (independent of HTTP client)."""

    CONVERSION_ACTION_TYPES = frozenset({"purchase", "omni_purchase", "lead", "complete_registration"})

    def normalize_page(
        self, raw_page: RawExtractionPage, ctx: NormalizationContext
    ) -> NormalizationBatchResult:
        valid: list[NormalizedMetricRecord] = []
        quarantined: list[QuarantinedRecord] = []

        for raw in raw_page.records:
            try:
                report_dt = date.fromisoformat(str(raw["date_start"]))
                c_id, ag_id, a_id = enforce_report_grain_ids(
                    ctx.report_type,
                    raw.get("campaign_id"),
                    raw.get("adset_id"),
                    raw.get("ad_id"),
                )

                breakdown_map = {dim: raw.get(dim) for dim in ctx.requested_breakdowns if dim in raw}
                b_key = compute_breakdown_key(breakdown_map)

                conversions = Decimal("0")
                for action in raw.get("actions") or []:
                    if action.get("action_type") in self.CONVERSION_ACTION_TYPES:
                        conversions += _parse_decimal(action.get("value"))

                conversion_value = Decimal("0")
                for action_val in raw.get("action_values") or []:
                    if action_val.get("action_type") in {"purchase", "omni_purchase"}:
                        conversion_value += _parse_decimal(action_val.get("value"))

                g_hash = compute_grain_hash(
                    org_id=ctx.org_id,
                    provider=ctx.provider,
                    ad_account_id=ctx.ad_account_id,
                    report_type=ctx.report_type,
                    report_date=report_dt,
                    external_campaign_id=c_id,
                    external_ad_group_id=ag_id,
                    external_ad_id=a_id,
                    breakdown_key=b_key,
                    attribution_window=ctx.attribution_window,
                )

                provider_metrics: dict[str, Any] = {}
                if "outbound_clicks" in raw:
                    provider_metrics["outbound_clicks"] = raw["outbound_clicks"]
                if "actions" in raw:
                    provider_metrics["raw_actions"] = raw["actions"]

                valid.append(
                    NormalizedMetricRecord(
                        org_id=ctx.org_id,
                        ad_account_id=ctx.ad_account_id,
                        provider=ctx.provider,
                        report_type=ctx.report_type,
                        report_date=report_dt,
                        external_account_id=ctx.external_account_id,
                        external_campaign_id=c_id,
                        external_ad_group_id=ag_id,
                        external_ad_id=a_id,
                        breakdown_key=b_key,
                        attribution_window=ctx.attribution_window,
                        grain_hash=g_hash,
                        account_currency=ctx.account_currency.upper(),
                        account_name=raw.get("account_name") or ctx.account_name,
                        campaign_name=raw.get("campaign_name"),
                        ad_group_name=raw.get("adset_name"),
                        ad_name=raw.get("ad_name"),
                        impressions=_parse_int(raw.get("impressions")),
                        clicks=_parse_int(raw.get("clicks")),
                        link_clicks=_parse_int(raw["inline_link_clicks"])
                        if raw.get("inline_link_clicks") is not None
                        else None,
                        spend=_parse_decimal(raw.get("spend")),
                        conversions=conversions,
                        conversion_value=conversion_value,
                        reach=_parse_int(raw["reach"]) if raw.get("reach") is not None else None,
                        frequency=_parse_decimal(raw["frequency"])
                        if raw.get("frequency") is not None
                        else None,
                        provider_dimensions=breakdown_map,
                        provider_metrics=provider_metrics,
                    )
                )
            except (KeyError, ValueError, TypeError) as exc:
                quarantined.append(QuarantinedRecord(raw_record=raw, reason=str(exc)))

        return NormalizationBatchResult(valid_records=valid, quarantined_records=quarantined)


class GoogleAdsRecordNormalizer:
    """Pure normalizer for Google Ads GAQL SearchStream rows (independent of HTTP client)."""

    def normalize_page(
        self, raw_page: RawExtractionPage, ctx: NormalizationContext
    ) -> NormalizationBatchResult:
        valid: list[NormalizedMetricRecord] = []
        quarantined: list[QuarantinedRecord] = []

        for raw in raw_page.records:
            try:
                segments = raw.get("segments") or {}
                metrics = raw.get("metrics") or {}
                campaign = raw.get("campaign") or {}
                ad_group = raw.get("adGroup") or raw.get("ad_group") or {}
                ad_group_ad = raw.get("adGroupAd") or raw.get("ad_group_ad") or {}
                ad_obj = ad_group_ad.get("ad") or {}

                report_dt = date.fromisoformat(str(segments["date"]))
                c_id, ag_id, a_id = enforce_report_grain_ids(
                    ctx.report_type,
                    str(campaign["id"]) if campaign.get("id") is not None else None,
                    str(ad_group["id"]) if ad_group.get("id") is not None else None,
                    str(ad_obj["id"]) if ad_obj.get("id") is not None else None,
                )

                breakdown_map: dict[str, Any] = {}
                for dim in ctx.requested_breakdowns:
                    if dim in segments:
                        breakdown_map[dim] = segments[dim]
                b_key = compute_breakdown_key(breakdown_map)

                cost_micros = Decimal(str(metrics.get("costMicros", metrics.get("cost_micros", 0))))
                spend = (cost_micros / MICRO_DIVISOR).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)

                g_hash = compute_grain_hash(
                    org_id=ctx.org_id,
                    provider=ctx.provider,
                    ad_account_id=ctx.ad_account_id,
                    report_type=ctx.report_type,
                    report_date=report_dt,
                    external_campaign_id=c_id,
                    external_ad_group_id=ag_id,
                    external_ad_id=a_id,
                    breakdown_key=b_key,
                    attribution_window=ctx.attribution_window,
                )

                provider_metrics: dict[str, Any] = {}
                sis = metrics.get("searchImpressionShare", metrics.get("search_impression_share"))
                if sis is not None:
                    provider_metrics["search_impression_share"] = str(sis)

                valid.append(
                    NormalizedMetricRecord(
                        org_id=ctx.org_id,
                        ad_account_id=ctx.ad_account_id,
                        provider=ctx.provider,
                        report_type=ctx.report_type,
                        report_date=report_dt,
                        external_account_id=ctx.external_account_id,
                        external_campaign_id=c_id,
                        external_ad_group_id=ag_id,
                        external_ad_id=a_id,
                        breakdown_key=b_key,
                        attribution_window=ctx.attribution_window,
                        grain_hash=g_hash,
                        account_currency=ctx.account_currency.upper(),
                        account_name=ctx.account_name,
                        campaign_name=campaign.get("name"),
                        ad_group_name=ad_group.get("name"),
                        ad_name=ad_obj.get("name"),
                        impressions=_parse_int(metrics.get("impressions")),
                        clicks=_parse_int(metrics.get("clicks")),
                        link_clicks=_parse_int(metrics.get("clicks")),
                        spend=spend,
                        conversions=_parse_decimal(metrics.get("conversions")),
                        conversion_value=_parse_decimal(
                            metrics.get("conversionsValue", metrics.get("conversions_value"))
                        ),
                        provider_dimensions=breakdown_map,
                        provider_metrics=provider_metrics,
                    )
                )
            except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
                quarantined.append(QuarantinedRecord(raw_record=raw, reason=str(exc)))

        return NormalizationBatchResult(valid_records=valid, quarantined_records=quarantined)
