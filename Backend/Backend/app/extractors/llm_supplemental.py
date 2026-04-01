"""
LLM supplemental extraction — discovers and extracts company-type-specific
financial metrics that are not part of the universal 9-field schema.

This pass runs after the deterministic extractor and the universal LLM verify
pass. It is only called when an OpenAI API key is configured.

The model is given:
  - The sector tag (financial / technology / energy / general)
  - The list of universal fields already extracted (so it does not duplicate them)
  - The most relevant document pages

It returns a list of additional metrics with values, evidence quotes, and
confidence scores. Fields with no value found are excluded from the response
by instruction — the output contains only fields that were actually present.

Confidence cap: 0.80 (same as universal LLM verify, below deterministic tiers).
"""

from __future__ import annotations

import json
import logging
import re

logger = logging.getLogger(__name__)

# Universal fields that the supplemental pass must never duplicate.
_UNIVERSAL_FIELDS = frozenset({
    "total_revenue",
    "gross_profit",
    "earnings_per_share",
    "net_income",
    "operating_income",
    "operating_margin",
    "gross_margin",
    "operating_expenses",
    "buybacks_and_dividends",
    "operating_cash_flow",
    "free_cash_flow",
})

# Bank-specific aliases that map to universal fields already extracted.
# If the model returns one of these names, it is a duplicate of a universal
# field and must be rejected regardless of the field_name used.
_BANK_ALIASES_OF_UNIVERSAL: frozenset[str] = frozenset({
    "non_interest_expense",
    "non_interest_expenses",
    "noninterest_expense",
    "noninterest_expenses",
    "total_non_interest_expense",
    "total_noninterest_expense",
})

# Sector-specific field suggestions sent to the model as guidance.
# The model is free to extract any metric it finds; these are hints, not limits.
_SECTOR_FIELD_HINTS: dict[str, str] = {
    "financial": (
        "For financial sector companies, the most important supplemental metrics are:\n"
        "- return_on_tangible_common_equity (RoTCE): percentage, e.g. 9.4\n"
        "- return_on_equity (RoE): percentage\n"
        "- net_interest_income: dollar amount\n"
        "- net_interest_margin (NIM): percentage\n"
        "- efficiency_ratio: percentage (lower is better for banks)\n"
        "- provision_for_credit_losses: dollar amount\n"
        "- cet1_ratio: percentage (Common Equity Tier 1 capital ratio)\n"
        "- tangible_book_value_per_share: dollar amount per share\n"
        "- non_interest_income: dollar amount\n"
        "- non_interest_expense: dollar amount\n"
        "- loan_loss_reserve: dollar amount\n"
        "- deposits: dollar amount\n"
        "Extract any of these that appear in the document, plus any other "
        "headline metrics specific to this company."
    ),
    "technology": (
        "For technology companies, the most important supplemental metrics are:\n"
        "- cloud_revenue: dollar amount\n"
        "- subscription_revenue: dollar amount\n"
        "- annual_recurring_revenue (ARR): dollar amount\n"
        "- research_and_development_expense: dollar amount\n"
        "- monthly_active_users (MAU): count in millions\n"
        "- daily_active_users (DAU): count in millions\n"
        "- gross_profit_margin_non_gaap: percentage\n"
        "- stock_based_compensation: dollar amount\n"
        "Extract any of these that appear in the document, plus any other "
        "headline metrics specific to this company."
    ),
    "energy": (
        "For energy companies, the most important supplemental metrics are:\n"
        "- production_volumes: barrels of oil equivalent per day\n"
        "- realized_price_per_boe: dollar amount per barrel\n"
        "- capital_expenditures: dollar amount\n"
        "- ebitda: dollar amount\n"
        "- net_debt: dollar amount\n"
        "- reserve_replacement_ratio: percentage\n"
        "Extract any of these that appear in the document, plus any other "
        "headline metrics specific to this company."
    ),
    "general": (
        "Extract the 4 to 6 most important financial metrics for this company "
        "that are not already in the universal schema. Focus on headline metrics "
        "that analysts and investors would use to assess performance. "
        "Examples: EBITDA, adjusted earnings, segment revenue, backlog, "
        "same-store sales, return on equity, debt-to-equity ratio."
    ),
}

_SYSTEM_PROMPT = """
You are a financial data extraction assistant for earnings documents.

Your task is to extract additional financial metrics that are important for
this specific company or sector but are NOT in the standard universal schema.

Rules:
- GAAP values are always preferred over non-GAAP / adjusted values.
- Only return fields where you found an actual value in the document.
- Do NOT return fields with null values — omit them entirely.
- Copy numbers exactly as they appear in the document. Never round or reformat.
- raw_value must be the exact string from the document (e.g. "9.4%" or "$2.7 billion").
- normalized_value must be the plain number without units (e.g. 9.4 for "9.4%", 2700000000 for "$2.7 billion").
- unit rules (STRICTLY follow these):
    * Dollar amounts (revenue, income, expense, cash, etc.) → "USD"
    * Percentage values (margin, ratio, yield, rate expressed as %) → "percent"
    * Per-share values (book value per share, tangible book value per share) → "USD_per_share"
    * Count / volume metrics (users, barrels, units) → "count"
    * Anything else → "other"
- Every field MUST include evidence_quote: a verbatim substring from the document text.
- Select values for the CURRENT reporting period only.
- confidence: 0.80 for a clear explicit value; 0.65 if uncertain or inferred.
- field_name: use snake_case (e.g. "return_on_tangible_common_equity").
- label: a short human-readable name (e.g. "Return on Tangible Common Equity").

Return a JSON object:
{
  "supplemental_fields": [
    {
      "field_name": "<snake_case identifier>",
      "label": "<human-readable name>",
      "raw_value": "<exact string from document>",
      "normalized_value": <plain number, no units>,
      "unit": "USD" | "percent" | "USD_per_share" | "count" | "other",
      "confidence": <0.0–0.80>,
      "evidence_quote": "<verbatim text from document>"
    }
  ]
}
""".strip()


def _number_in_evidence(raw_str: str, evidence: str) -> bool:
    """
    Return True if the numeric part of raw_str can be found verbatim in evidence.

    This guards against hallucination: if the model returns a value that does
    not appear anywhere in the evidence quote it provided, the field is rejected.

    Strategy: extract all digit sequences (with optional commas/dots) from
    raw_str and check that at least one of them appears in the evidence text.
    This is intentionally lenient — we only require that the core digits match,
    not the exact formatted string.
    """
    # Pull out all runs of digits (ignoring $, B, M, %, etc.)
    digits = re.findall(r"\d[\d,\.]*", raw_str)
    if not digits:
        # raw_str has no digits at all — cannot verify
        return False
    evidence_lower = evidence.lower()
    for d in digits:
        # Strip commas for comparison (document may use "1,688" or "1688")
        d_plain = d.replace(",", "")
        if d_plain in evidence_lower.replace(",", ""):
            return True
    return False


def _infer_unit(raw: str, model_unit: str, field_name: str) -> str:
    """
    Determine the correct unit for a supplemental field.

    Priority:
      1. If raw_value contains a % sign → "percent"
      2. If raw_value contains a $ or known scale word (billion/million/thousand/B/M/K)
         and the field name does not contain "per_share" → "USD"
      3. If field_name contains "per_share" → "USD_per_share"
      4. Otherwise fall back to what the model returned, normalised to a known value.
    """
    raw_l = raw.lower()

    if "%" in raw:
        return "percent"

    has_dollar = "$" in raw
    has_scale  = any(s in raw_l for s in ("billion", "million", "thousand", " b", " m", " k"))
    if (has_dollar or has_scale) and "per_share" not in field_name:
        return "USD"

    if "per_share" in field_name or "per share" in raw_l:
        return "USD_per_share"

    # Normalise model-returned unit to the allowed set
    mu = model_unit.lower().strip()
    if mu in {"usd", "dollar", "dollars"}:
        return "USD"
    if mu in {"percent", "percentage", "%"}:
        return "percent"
    if mu in {"usd_per_share", "per_share"}:
        return "USD_per_share"
    if mu in {"count", "units", "number"}:
        return "count"

    return "other"


def extract_supplemental_fields(
    client,
    pages: list[dict],
    sector: str,
    existing_extractions: dict[str, dict],
    model: str = "gpt-4o-mini",
) -> list[dict]:
    """
    Run the supplemental LLM extraction pass.

    Args:
        client:               OpenAI client (None → skip, returns empty list)
        pages:                structured page dicts from pdf_service
        sector:               sector tag from sector_service.detect_sector
        existing_extractions: universal fields already extracted (to avoid duplication)
        model:                OpenAI model name

    Returns:
        List of supplemental extraction dicts. Each dict has:
          field_name, label, raw_value, normalized_value, unit,
          confidence, evidence_quote, evidence_ref, method, status
        Only fields with actual values are included.
    """
    if client is None:
        return []

    # Build context from the most relevant pages (up to 20k chars)
    CONTEXT_LIMIT = 20_000
    context_parts: list[str] = []
    chars_used = 0
    for page in pages:
        text = (page.get("text") or "").strip()
        if not text:
            continue
        block = f"[Page {page.get('page_num', 0)}]\n{text}"
        if chars_used + len(block) > CONTEXT_LIMIT and context_parts:
            break
        context_parts.append(block)
        chars_used += len(block)

    context = "\n\n".join(context_parts)
    if not context.strip():
        return []

    # List already-extracted universal field names so the model avoids them
    extracted_names = [
        f for f, ex in existing_extractions.items()
        if ex.get("status") == "extracted" and f in _UNIVERSAL_FIELDS
    ]
    already_have = ", ".join(extracted_names) if extracted_names else "none"

    sector_guidance = _SECTOR_FIELD_HINTS.get(sector, _SECTOR_FIELD_HINTS["general"])

    user_prompt = (
        f"Sector: {sector}\n\n"
        f"Universal fields already extracted (do NOT duplicate these):\n"
        f"{already_have}\n\n"
        f"{sector_guidance}\n\n"
        f"DOCUMENT TEXT:\n{context}"
    )

    try:
        response = client.chat.completions.create(
            model=model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user",   "content": user_prompt},
            ],
        )
        payload = json.loads(response.choices[0].message.content)
        raw_fields = payload.get("supplemental_fields")
        if not isinstance(raw_fields, list):
            return []

        from app.services.normalize import parse_number_with_scale

        results: list[dict] = []
        seen_names: set[str] = set()

        for item in raw_fields:
            if not isinstance(item, dict):
                continue

            field_name = str(item.get("field_name", "")).strip().lower().replace(" ", "_")
            if not field_name:
                continue
            if field_name in _UNIVERSAL_FIELDS:
                continue
            # Reject bank-specific aliases that duplicate universal fields
            if field_name in _BANK_ALIASES_OF_UNIVERSAL:
                logger.debug("Supplemental: skipping %s (alias of operating_expenses)", field_name)
                continue
            if field_name in seen_names:
                continue

            raw_val = item.get("raw_value")
            norm_val = item.get("normalized_value")
            evidence = item.get("evidence_quote")

            # Must have at least a raw value and evidence to be trustworthy
            if not raw_val or not evidence:
                continue

            raw_str = str(raw_val).strip()
            evidence_str = str(evidence).strip()

            # Hallucination guard: the numeric value in raw_str must appear in
            # the evidence quote. If it does not, the model invented the number.
            number_verified = _number_in_evidence(raw_str, evidence_str)
            if not number_verified:
                logger.warning(
                    "Supplemental: rejecting %s — raw_value %r not found in evidence %r",
                    field_name, raw_str, evidence_str[:120],
                )
                continue

            # Always re-parse normalized_value from raw_value so that the
            # canonical float is correct regardless of what the model returned.
            parsed = parse_number_with_scale(raw_str)
            if parsed is not None:
                norm_val = parsed
            elif isinstance(norm_val, (int, float)):
                norm_val = float(norm_val)
            else:
                norm_val = None

            # Derive the correct unit from the raw string when the model is wrong.
            unit = _infer_unit(raw_str, str(item.get("unit") or "other"), field_name)

            # Downgrade confidence if the number was not clearly in the evidence.
            # (number_verified is True here, but the model may still have set 0.80
            # when the value was inferred rather than explicit — honour the model's
            # own lower score but never exceed 0.80.)
            model_conf = float(item.get("confidence") or 0.80)
            confidence = min(model_conf, 0.80)

            label = str(item.get("label") or field_name.replace("_", " ").title())

            seen_names.add(field_name)
            results.append({
                "field_name":       field_name,
                "label":            label,
                "raw_value":        raw_str,
                "normalized_value": norm_val,
                "unit":             unit,
                "confidence":       confidence,
                "evidence_quote":   evidence_str[:400],
                "evidence_ref":     "llm_supplemental",
                "method":           "llm_supplemental",
                "status":           "extracted",
            })

        return results

    except Exception:
        logger.exception("Supplemental LLM extraction failed; returning empty list")
        return []
