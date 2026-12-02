from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable

from app.db.models import AggregationBehavior
from app.modules.connectors.contracts import NormalizedMetricRecord


class NonAdditiveMetricAggregationError(ValueError):
    """Raised when a query attempts to SUM or roll up a non-additive metric (e.g. reach)."""


class MixedCurrencyAggregationError(ValueError):
    """Raised when currency-denominated metrics are summed across multiple currencies."""


@dataclass(frozen=True)
class MetricSemanticSpec:
    canonical_name: str
    aggregation_behavior: AggregationBehavior
    is_currency_scoped: bool = False
    numerator: str | None = None
    denominator: str | None = None
    multiplier: Decimal = Decimal("1")


CANONICAL_METRICS: dict[str, MetricSemanticSpec] = {
    "impressions": MetricSemanticSpec("impressions", AggregationBehavior.SUM),
    "clicks": MetricSemanticSpec("clicks", AggregationBehavior.SUM),
    "link_clicks": MetricSemanticSpec("link_clicks", AggregationBehavior.SUM),
    "spend": MetricSemanticSpec("spend", AggregationBehavior.SUM, is_currency_scoped=True),
    "conversions": MetricSemanticSpec("conversions", AggregationBehavior.SUM),
    "conversion_value": MetricSemanticSpec(
        "conversion_value", AggregationBehavior.SUM, is_currency_scoped=True
    ),
    # Derived ratio metrics: NEVER average daily ratios; always recompute from summed components
    "ctr": MetricSemanticSpec(
        "ctr",
        AggregationBehavior.RATIO_FROM_COMPONENTS,
        numerator="clicks",
        denominator="impressions",
    ),
    "cpc": MetricSemanticSpec(
        "cpc",
        AggregationBehavior.RATIO_FROM_COMPONENTS,
        is_currency_scoped=True,
        numerator="spend",
        denominator="clicks",
    ),
    "cpm": MetricSemanticSpec(
        "cpm",
        AggregationBehavior.RATIO_FROM_COMPONENTS,
        is_currency_scoped=True,
        numerator="spend",
        denominator="impressions",
        multiplier=Decimal("1000"),
    ),
    "roas": MetricSemanticSpec(
        "roas",
        AggregationBehavior.RATIO_FROM_COMPONENTS,
        numerator="conversion_value",
        denominator="spend",
    ),
    # Non-additive metrics: strictly forbidden when rolling up multiple rows
    "reach": MetricSemanticSpec("reach", AggregationBehavior.NON_ADDITIVE),
    "frequency": MetricSemanticSpec("frequency", AggregationBehavior.NON_ADDITIVE),
    "search_impression_share": MetricSemanticSpec(
        "search_impression_share", AggregationBehavior.NON_ADDITIVE
    ),
}


def compute_ratio(
    numerator_val: Decimal | int,
    denominator_val: Decimal | int,
    multiplier: Decimal = Decimal("1"),
) -> Decimal:
    den = Decimal(denominator_val)
    if den == 0:
        return Decimal("0")
    raw = (Decimal(numerator_val) * multiplier) / den
    return raw.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def aggregate_metric_group(
    rows: Iterable[NormalizedMetricRecord],
    requested_metrics: list[str],
) -> dict[str, Decimal | int | None]:
    """
    Safely aggregates a group of normalized rows while strictly enforcing:
    1. Non-additive metrics cannot be rolled up across >1 row.
    2. Currency-scoped metrics cannot be summed across mixed account currencies.
    3. Ratios (CTR, CPC, CPM, ROAS) are recomputed from summed numerators & denominators.
    """
    row_list = list(rows)
    if not row_list:
        return {}

    is_multi_row_rollup = len(row_list) > 1
    currencies = {r.account_currency for r in row_list}

    for metric_name in requested_metrics:
        spec = CANONICAL_METRICS.get(metric_name)
        if spec is None:
            continue
        if is_multi_row_rollup and spec.aggregation_behavior == AggregationBehavior.NON_ADDITIVE:
            raise NonAdditiveMetricAggregationError(
                f"Metric '{metric_name}' is non-additive and cannot be summed across {len(row_list)} rows"
            )
        if spec.is_currency_scoped and len(currencies) > 1:
            raise MixedCurrencyAggregationError(
                f"Cannot aggregate currency metric '{metric_name}' across mixed currencies: {sorted(currencies)}"
            )

    totals: dict[str, Decimal | int] = {
        "impressions": sum(r.impressions for r in row_list),
        "clicks": sum(r.clicks for r in row_list),
        "link_clicks": sum((r.link_clicks or 0) for r in row_list),
        "spend": sum((r.spend for r in row_list), Decimal("0")),
        "conversions": sum((r.conversions for r in row_list), Decimal("0")),
        "conversion_value": sum((r.conversion_value for r in row_list), Decimal("0")),
    }

    result: dict[str, Decimal | int | None] = {}
    for metric_name in requested_metrics:
        spec = CANONICAL_METRICS.get(metric_name)
        if spec is None:
            # Provider-specific metric: only return directly for single-row exact grain
            if is_multi_row_rollup:
                raise NonAdditiveMetricAggregationError(
                    f"Unregistered provider metric '{metric_name}' cannot be rolled up without explicit aggregation behavior"
                )
            val = row_list[0].provider_metrics.get(metric_name)
            result[metric_name] = Decimal(str(val)) if val is not None else None
            continue

        if spec.aggregation_behavior == AggregationBehavior.SUM:
            result[metric_name] = totals[metric_name]
        elif spec.aggregation_behavior == AggregationBehavior.RATIO_FROM_COMPONENTS:
            assert spec.numerator is not None and spec.denominator is not None
            result[metric_name] = compute_ratio(
                totals[spec.numerator], totals[spec.denominator], spec.multiplier
            )
        elif spec.aggregation_behavior == AggregationBehavior.NON_ADDITIVE:
            single = row_list[0]
            if metric_name == "reach":
                result[metric_name] = single.reach
            elif metric_name == "frequency":
                result[metric_name] = single.frequency
            else:
                raw_val = single.provider_metrics.get(metric_name)
                result[metric_name] = Decimal(str(raw_val)) if raw_val is not None else None

    return result
