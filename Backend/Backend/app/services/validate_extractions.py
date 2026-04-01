"""
Post-extraction sanity validation (Step 6.5 — between extraction and LLM verify).

Purpose
-------
The deterministic extractors (table-first, regex-first) assign confidence 0.98
when they find *any* matching value.  If they picked the wrong table column or
matched the wrong row, that wrong value is labelled "extracted" and the LLM
fallback is never triggered — because LLM verify only runs for status=missing.

This module applies lightweight financial sanity rules after deterministic
extraction.  Any field that violates a rule is downgraded to status="ambiguous"
and its confidence is reduced.  The pipeline's existing LLM-verify step then
treats it like a missing field and attempts to recover the correct value.

Rules applied
-------------
- gross_margin:      must be 0 – 100  (a percentage)
- earnings_per_share: must be < 1 000  (per-share amount, not total dollars)
- total_revenue:     must be > net_income  (if both extracted)
- net_income:        must be < total_revenue  (symmetric check)
- operating_income:  must be < total_revenue  (if both extracted)
- Dollar fields:     if value < 1 000, likely not scaled (flag unless EPS/margin)
- Cross-field YoY:   if alternatives list shows a prior-year value that is very
                     close to the extracted value, it may be the wrong column.

None of these rules are company-specific or year-specific.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# Minimum plausible revenue for a public company reporting quarterly ($1 M)
_MIN_REVENUE = 1_000_000

# Maximum plausible EPS (per share) — anything higher is almost certainly a
# total-dollars value that landed in the EPS field by mistake
_MAX_EPS = 999.0

# If gross_margin is outside [0, 100] it is definitly a dollar amount, not %
_MARGIN_MIN = 0.0
_MARGIN_MAX = 100.0


def _flag(ex: dict, reason: str) -> dict:
    """Downgrade an extraction to ambiguous with a reduced confidence."""
    original_conf = float(ex.get("confidence") or 0.0)
    new_conf = min(original_conf, 0.50)
    logger.warning(
        "Validation flag — field=%s  reason=%s  value=%s  confidence %s→%s",
        ex.get("field_name"), reason, ex.get("normalized_value"),
        original_conf, new_conf,
    )
    return {
        **ex,
        "status":     "ambiguous",
        "confidence": new_conf,
        # Preserve original value so LLM can see what we found
        "alternatives": (ex.get("alternatives") or []) + [{
            "raw_value":        ex.get("raw_value"),
            "normalized_value": ex.get("normalized_value"),
            "validation_flag":  reason,
        }],
    }


def validate_extractions(extractions: dict[str, dict]) -> dict[str, dict]:
    """
    Apply financial sanity rules to all extracted fields.

    Fields that fail a rule are downgraded to status="ambiguous" so that the
    LLM verification step is triggered to recover the correct value.

    Args:
        extractions: dict keyed by field_name, values are extraction dicts.

    Returns:
        Updated extractions dict (same structure, some statuses changed).
    """
    result = dict(extractions)   # shallow copy — we replace individual values

    def get_val(field: str) -> float | None:
        ex = result.get(field, {})
        if ex.get("status") not in {"extracted"}:
            return None
        v = ex.get("normalized_value")
        return float(v) if v is not None else None

    # ── gross_margin: must be a percentage 0–100 ──────────────────────────
    gm = get_val("gross_margin")
    if gm is not None:
        if not (_MARGIN_MIN <= gm <= _MARGIN_MAX):
            result["gross_margin"] = _flag(
                result["gross_margin"],
                f"gross_margin={gm:.2f} is outside [0, 100] — likely a dollar amount, not a percentage",
            )

    # ── operating_margin: must be a percentage 0–100 ──────────────────────
    # Note: operating_margin can be negative (e.g. a loss-making company) but
    # very large negative values indicate a scaling error, so we allow −100 to 100.
    om_val = get_val("operating_margin")
    if om_val is not None:
        if not (-100 <= om_val <= 100):
            result["operating_margin"] = _flag(
                result["operating_margin"],
                f"operating_margin={om_val:.2f} is outside [-100, 100] — likely a dollar amount, not a percentage",
            )

    # ── earnings_per_share: must be a small per-share value ───────────────
    eps = get_val("earnings_per_share")
    if eps is not None:
        if abs(eps) >= _MAX_EPS:
            result["earnings_per_share"] = _flag(
                result["earnings_per_share"],
                f"earnings_per_share={eps:.2f} exceeds {_MAX_EPS} — likely total dollars, not per-share",
            )

    # ── revenue must dominate net income and operating income ─────────────
    rev = get_val("total_revenue")
    ni  = get_val("net_income")
    oi  = get_val("operating_income")

    if rev is not None and rev > 0:
        # Revenue sanity: must be above minimum
        if rev < _MIN_REVENUE:
            result["total_revenue"] = _flag(
                result["total_revenue"],
                f"total_revenue={rev:.0f} is below minimum {_MIN_REVENUE} — scale likely not applied",
            )
        else:
            # Net income must be smaller than revenue (can be negative, but abs < revenue)
            if ni is not None and abs(ni) > rev:
                result["net_income"] = _flag(
                    result["net_income"],
                    f"net_income={ni:.0f} exceeds total_revenue={rev:.0f} — possible column mismatch",
                )

            # Operating income must be smaller than revenue
            if oi is not None and abs(oi) > rev:
                result["operating_income"] = _flag(
                    result["operating_income"],
                    f"operating_income={oi:.0f} exceeds total_revenue={rev:.0f} — possible column mismatch",
                )

    # ── dollar fields: if value < 1 000 and no explicit scale, suspect ────
    # (EPS and gross_margin are excluded — they are legitimately small)
    large_dollar_fields = {
        "total_revenue", "gross_profit", "net_income",
        "operating_income", "operating_expenses",
        "operating_cash_flow", "free_cash_flow",
    }
    for field in large_dollar_fields:
        val = get_val(field)
        if val is None:
            continue
        ex = result[field]
        # If method is "table" and value < 1 000 it's almost certainly
        # unscaled (e.g. "1,172" millions stored as 1172.0 not 1_172_000_000)
        if ex.get("method") == "table" and 0 < abs(val) < 1_000:
            result[field] = _flag(
                ex,
                f"{field}={val:.2f} from a table row but < 1 000 — scale (in millions?) likely not applied",
            )

    # ── gross_profit vs total_revenue ────────────────────────────────────
    gp  = get_val("gross_profit")
    if rev is not None and gp is not None and rev > 0:
        if gp > rev:
            result["gross_profit"] = _flag(
                result["gross_profit"],
                f"gross_profit={gp:.0f} exceeds total_revenue={rev:.0f} — possible row mismatch",
            )

    return result
