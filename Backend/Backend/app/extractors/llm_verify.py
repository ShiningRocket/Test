"""
LLM verification — Step 5 of the pipeline.

Called only when an OpenAI API key is configured. Targets fields that are
still missing or ambiguous after deterministic extraction.

Confidence cap: 0.80 for LLM-sourced values (below the 0.90–1.00 range
achieved by table/regex extraction, so deterministic results always win).
"""

from __future__ import annotations

import json
import logging

logger = logging.getLogger(__name__)

CORE_FIELDS = [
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
]

_FIELD_DESCRIPTIONS = {
    "total_revenue":          "total revenues or net revenues for the reported quarter (GAAP)",
    "gross_profit":           "gross profit (revenues minus cost of revenues, GAAP)",
    "earnings_per_share":     "diluted EPS for the quarter (GAAP preferred); a per-share dollar amount",
    "net_income":             "net income attributable to common stockholders (GAAP preferred)",
    "operating_income":       "income from operations / operating income (GAAP preferred); dollar amount",
    "operating_margin":       "operating income as a % of revenue (e.g. 4.1); plain number, not a string",
    "gross_margin":           "gross profit margin as a % (e.g. 17.2); plain number, not a string",
    "operating_expenses":     "total operating expenses (GAAP)",
    "buybacks_and_dividends": "share repurchases, buybacks, dividends, or capital returned to shareholders",
    "operating_cash_flow":    "net cash provided by operating activities",
    "free_cash_flow":         "free cash flow (operating cash flow minus capital expenditures)",
}

# Keywords used to score page relevance so the LLM receives the most useful context
_FIELD_KEYWORDS: dict[str, list[str]] = {
    "total_revenue":          ["revenue", "revenues", "net revenue", "net sales"],
    "gross_profit":           ["gross profit", "cost of revenue", "cost of goods"],
    "earnings_per_share":     ["earnings per share", "eps", "diluted", "per share"],
    "net_income":             ["net income", "net earnings", "net loss"],
    "operating_income":       ["operating income", "income from operations", "ebit"],
    "operating_margin":       ["operating margin", "ebit margin"],
    "gross_margin":           ["gross margin", "gross profit margin"],
    "operating_expenses":     ["operating expenses", "total expenses", "costs and expenses"],
    "buybacks_and_dividends": ["repurchase", "buyback", "dividend", "capital return"],
    "operating_cash_flow":    ["operating activities", "cash from operating", "operating cash"],
    "free_cash_flow":         ["free cash flow", "capital expenditure", "capex"],
}

_SYSTEM_PROMPT = """
You are a financial data extraction assistant for earnings documents.
The user message contains text extracted from an earnings call transcript or prepared report.

Locate the specific financial metrics listed in the user prompt.
Return ONLY JSON — no markdown, no explanation.

Rules:
- GAAP values are always preferred over non-GAAP / adjusted values.
- Use exact numbers from the document; never invent or calculate values.
- For dollar amounts, include the scale in raw_value (e.g. "$21.6 billion", "22,496", "$4.1B").
- earnings_per_share: per-share dollar amount only (e.g. "1.96").
- gross_margin / operating_margin: percentage number only (e.g. "17.2").
- Every extracted value MUST include evidence_quote: a verbatim substring from the text.
- Select values for the CURRENT reporting period only — not prior-year comparisons.
- If a field is absent, set status "missing" with null values.
- confidence: 0.80 for a clear explicit value; 0.65 if uncertain or inferred.

Return a JSON object:
{
  "fields": [
    {
      "field_name": "<one of the requested fields>",
      "raw_value": "<string as it appears, or null>",
      "normalized_value": <number or null>,
      "period": "<e.g. Q2 2025 or null>",
      "confidence": <0.0–0.80>,
      "evidence_quote": "<verbatim text or null>",
      "status": "extracted" | "missing" | "ambiguous"
    }
  ]
}
""".strip()


def verify_missing_fields(
    client,
    pages: list[dict],
    extractions: dict[str, dict],
    model: str = "gpt-4o-mini",
) -> dict[str, dict]:
    """
    For any core field still missing or ambiguous, call the LLM with targeted context.

    Args:
        client:      OpenAI client (None → skip)
        pages:       structured page dicts from pdf_service
        extractions: current extraction dict keyed by field_name
        model:       OpenAI model name

    Returns:
        Updated extractions dict with LLM-filled values merged in.
    """
    if client is None:
        return extractions

    missing = [
        f for f in CORE_FIELDS
        if extractions.get(f, {}).get("status") in {"missing", "ambiguous", None}
        or extractions.get(f) is None
    ]
    if not missing:
        return extractions

    # Build context: score pages by keyword relevance, fill up to char limit
    CONTEXT_LIMIT = 28_000
    all_keywords = [kw for f in missing for kw in _FIELD_KEYWORDS.get(f, [])]
    kw_lower = [k.lower() for k in all_keywords]

    def page_score(page: dict) -> int:
        text = (page.get("text") or "").lower()
        return sum(1 for kw in kw_lower if kw in text)

    sorted_pages = sorted(enumerate(pages), key=lambda ip: (-page_score(ip[1]), ip[0]))

    context_parts: list[str] = []
    chars_used = 0
    for orig_idx, page in sorted_pages:
        text = (page.get("text") or "").strip()
        if not text:
            continue
        block = f"[Page {page.get('page_num', orig_idx + 1)}]\n{text}"
        if chars_used + len(block) > CONTEXT_LIMIT and context_parts:
            break
        context_parts.append(block)
        chars_used += len(block)

    context = "\n\n".join(context_parts)

    field_list = "\n".join(f"- {f}: {_FIELD_DESCRIPTIONS[f]}" for f in missing)
    user_prompt = (
        f"Locate the following metrics in the earnings document text below.\n"
        f"Only extract these specific fields:\n{field_list}\n\n"
        f"Preferred accounting basis: GAAP.\n"
        f"Select values for the CURRENT reporting period only.\n\n"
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
        fields_list = payload.get("fields")
        if not isinstance(fields_list, list):
            return extractions

        from app.services.normalize import parse_number_with_scale

        for item in fields_list:
            if not isinstance(item, dict):
                continue
            fname = str(item.get("field_name", "")).strip()
            if fname not in missing:
                continue
            if item.get("status") != "extracted":
                continue

            raw_val  = item.get("raw_value")
            norm_val = item.get("normalized_value")

            if isinstance(raw_val, str) and raw_val.strip():
                parsed = parse_number_with_scale(raw_val)
                norm_val = parsed if parsed is not None else (
                    float(norm_val) if isinstance(norm_val, (int, float)) else None
                )

            confidence = min(float(item.get("confidence") or 0.80), 0.80)

            extractions[fname] = {
                "field_name":       fname,
                "raw_value":        raw_val,
                "normalized_value": norm_val,
                "confidence":       confidence,
                "evidence_quote":   item.get("evidence_quote"),
                "evidence_ref":     "llm_verify",
                "method":           "llm_verify",
                "status":           "extracted",
                "alternatives":     None,
            }

    except Exception:
        logger.exception("LLM verification failed; returning partial extractions")

    return extractions
