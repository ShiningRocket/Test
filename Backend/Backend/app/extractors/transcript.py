"""
Transcript extractor — regex-first, page-by-page.

Confidence tiers:
  0.92  direct explicit statement  ("net income was $4.1 billion")
  0.80  implicit / derived         (operating_income derived from pre-tax income proxy)
  0.75  text summary               (buybacks prose fallback)

Fields still missing after this pass go to llm_verify.py.
"""

from __future__ import annotations

import re

from app.services.normalize import parse_number_with_scale
from app.services.meta_inference import infer_company, infer_quarter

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

# Number capture fragment — handles "$21.6 billion", "21.6B", "4,100", etc.
_NUM = r"\$?([\d,\.]+(?:\s*(?:billion|million|trillion|B|M|T))?)"

TRANSCRIPT_PATTERNS: dict[str, list[re.Pattern]] = {
    "total_revenue": [
        # Standard
        re.compile(r"(?:total\s+)?net?\s*revenues?\s+(?:of|were|was)\s+" + _NUM, re.I),
        re.compile(r"(?:total\s+)?revenues?\s+(?:of|were|was)\s+" + _NUM, re.I),
        re.compile(r"(?:total\s+)?revenues?\s+(?:increased?|declined?|fell|grew)\s+\S+\s+to\s+" + _NUM, re.I),
        re.compile(_NUM + r"\s+(?:of\s+)?(?:total\s+)?net?\s*revenues?", re.I),
        re.compile(r"reported\s+(?:total\s+)?revenues?\s+of\s+" + _NUM, re.I),
        re.compile(r"revenues?\s+(?:for|in)\s+the\s+(?:quarter|period)\s+(?:were|was|of)\s+" + _NUM, re.I),
        re.compile(r"(?:total\s+)?net\s+sales\s+(?:of|were|was)\s+" + _NUM, re.I),
        # Bank-specific: "revenues of $X on" (Citi style: "EPS of $1.96 on $21.6 billion of revenues")
        re.compile(_NUM + r"\s+(?:of|in)\s+revenues?", re.I),
        # Bank: total net revenue = NII + non-interest income
        re.compile(r"total\s+net\s+revenues?\s+(?:of|were|was|totaled?)\s+" + _NUM, re.I),
        re.compile(r"net\s+revenues?\s+(?:of|were|was|totaled?)\s+" + _NUM, re.I),
    ],
    "gross_profit": [
        re.compile(r"gross\s+profit\s+(?:of|was|were)\s+" + _NUM, re.I),
        re.compile(_NUM + r"\s+(?:in\s+)?gross\s+profit", re.I),
        re.compile(r"gross\s+profit\s+(?:increased?|declined?)\s+\S+\s+to\s+" + _NUM, re.I),
    ],
    "earnings_per_share": [
        re.compile(r"(?:diluted\s+)?(?:earnings?|eps)\s+per\s+(?:diluted\s+)?share\s+(?:of|was|were)\s+\$?([\d,\.]+)", re.I),
        re.compile(r"(?:diluted\s+)?eps\s+(?:of|was|were)\s+\$?([\d,\.]+)", re.I),
        re.compile(r"(?:reported|earned)\s+\$?([\d,\.]+)\s+per\s+(?:diluted\s+)?share", re.I),
        re.compile(r"eps\s+of\s+\$?([\d,\.]+)", re.I),
        re.compile(r"\$?([\d,\.]+)\s+per\s+(?:diluted\s+)?share", re.I),
        re.compile(r"(?:diluted\s+)?eps\s+(?:of\s+)?\$?([\d,\.]+)", re.I),
    ],
    "net_income": [
        re.compile(r"net\s+income\s+(?:of|was|were|attributable\s+to\s+\S+\s+of)\s+" + _NUM, re.I),
        re.compile(r"net\s+(?:income|earnings)\s+attributable\s+to\s+(?:common\s+)?stockholders\s+(?:was|were|of)\s+" + _NUM, re.I),
        re.compile(r"net\s+(?:income|earnings)\s+(?:was|were|of)\s+" + _NUM, re.I),
        re.compile(_NUM + r"\s+(?:of\s+)?net\s+(?:income|earnings)", re.I),
        re.compile(r"reported\s+net\s+income\s+of\s+" + _NUM, re.I),
    ],
    "operating_income": [
        # Standard
        re.compile(r"(?:operating|pre-?tax)\s+income\s+(?:of|was|were)\s+" + _NUM, re.I),
        re.compile(r"income\s+from\s+operations\s+(?:of|was|were)\s+" + _NUM, re.I),
        re.compile(_NUM + r"\s+(?:in\s+)?(?:operating\s+income|income\s+from\s+operations)", re.I),
        re.compile(r"operating\s+income\s+(?:increased?|declined?)\s+\S+\s+to\s+" + _NUM, re.I),
        re.compile(r"ebit\s+(?:of|was|were)\s+" + _NUM, re.I),
        # Bank-specific: "income before taxes", "pre-tax earnings", "pretax income"
        re.compile(r"income\s+before\s+(?:income\s+)?taxes?\s+(?:of|was|were)\s+" + _NUM, re.I),
        re.compile(r"pre-?tax\s+(?:earnings?|profit|income)\s+(?:of|was|were)\s+" + _NUM, re.I),
        re.compile(_NUM + r"\s+(?:of\s+)?(?:pre-?tax\s+(?:income|earnings?)|income\s+before\s+taxes?)", re.I),
        re.compile(r"pre-?tax\s+income\s+(?:increased?|declined?)\s+\S+\s+to\s+" + _NUM, re.I),
        # "profit before tax"
        re.compile(r"profit\s+before\s+tax\s+(?:of|was|were)\s+" + _NUM, re.I),
    ],
    "operating_margin": [
        re.compile(r"operating\s+margin\s+(?:of|was|were)\s+([\d,\.]+)\s*%", re.I),
        re.compile(r"([\d,\.]+)\s*%\s+operating\s+margin", re.I),
        re.compile(r"operating\s+margin\s+(?:improved|declined|increased|decreased|expanded?|contracted?)\s+(?:\S+\s+)?to\s+([\d,\.]+)\s*%", re.I),
        re.compile(r"operating\s+margin\s+of\s+([\d,\.]+)%", re.I),
        re.compile(r"ebit\s+margin\s+(?:of|was|were)\s+([\d,\.]+)\s*%", re.I),
        re.compile(r"([\d,\.]+)\s*%\s+ebit\s+margin", re.I),
        # Bank: "efficiency ratio" is the inverse of operating margin; skip — too different
        # Bank: "return on tangible common equity" / RoTCE is not operating margin
    ],
    "gross_margin": [
        re.compile(r"gross\s+margin\s+(?:of|was|were)\s+([\d,\.]+)\s*%", re.I),
        re.compile(r"([\d,\.]+)\s*%\s+gross\s+margin", re.I),
        re.compile(r"gross\s+(?:profit\s+)?margin\s+(?:improved|declined|increased|decreased)\s+to\s+([\d,\.]+)\s*%", re.I),
        re.compile(r"gross\s+margin\s+(?:expanded?|contracted?)\s+(?:\S+\s+)?to\s+([\d,\.]+)\s*%", re.I),
        re.compile(r"gross\s+margin\s+of\s+([\d,\.]+)%", re.I),
        # Net interest margin (banks) — structurally equivalent to gross margin for financial firms
        re.compile(r"net\s+interest\s+margin\s+(?:of|was|were)\s+([\d,\.]+)\s*%", re.I),
        re.compile(r"([\d,\.]+)\s*%\s+net\s+interest\s+margin", re.I),
        re.compile(r"nim\s+(?:of|was|were)\s+([\d,\.]+)\s*%", re.I),
    ],
    "operating_expenses": [
        re.compile(r"(?:total\s+)?(?:operating\s+)?expenses?\s+(?:of|were|was)\s+" + _NUM, re.I),
        re.compile(r"(?:total\s+)?(?:operating\s+)?expenses?\s+(?:totaled?|amounted\s+to)\s+" + _NUM, re.I),
        re.compile(_NUM + r"\s+(?:in\s+)?(?:total\s+)?(?:operating\s+)?expenses?", re.I),
        # Bank: "non-interest expense", "non-interest expenses"
        re.compile(r"non-?interest\s+expenses?\s+(?:of|were|was)\s+" + _NUM, re.I),
        re.compile(r"non-?interest\s+expenses?\s+(?:totaled?|came\s+in\s+at)\s+" + _NUM, re.I),
        re.compile(_NUM + r"\s+(?:in\s+)?non-?interest\s+expenses?", re.I),
        # "expenses of $X" (Citi: "Expenses of $13.4 billion")
        re.compile(r"\bexpenses?\s+of\s+" + _NUM, re.I),
    ],
    "buybacks_and_dividends": [
        re.compile(r"repurchased?\s+" + _NUM + r"(?:\s+(?:of|in)\s+(?:common\s+)?stock)?", re.I),
        re.compile(_NUM + r"\s+(?:in\s+)?(?:share\s+)?(?:repurchase|buyback)s?", re.I),
        re.compile(r"returned?\s+" + _NUM + r"\s+(?:in\s+)?(?:capital|to\s+shareholders?|to\s+stockholders?)", re.I),
        re.compile(r"(?:returned?|distributed?)\s+" + _NUM + r"\s+to\s+(?:shareholders?|stockholders?|investors?)", re.I),
        re.compile(r"(?:buyback|repurchase)\s+of\s+" + _NUM, re.I),
        re.compile(r"capital\s+return(?:ed)?\s+(?:of|was|were|totaled?)\s+" + _NUM, re.I),
        re.compile(r"dividends?\s+(?:of|paid\s+of|totaling)\s+" + _NUM, re.I),
        re.compile(_NUM + r"\s+in\s+(?:total\s+)?capital\s+return(?:ed)?", re.I),
    ],
    "operating_cash_flow": [
        re.compile(r"(?:net\s+)?cash\s+(?:provided\s+by|from)\s+operating\s+activities\s+(?:of|was|were)\s+" + _NUM, re.I),
        re.compile(r"operating\s+cash\s+flow\s+(?:of|was|were)\s+" + _NUM, re.I),
        re.compile(_NUM + r"\s+(?:in\s+)?(?:operating\s+cash\s+flow|cash\s+from\s+operations)", re.I),
        re.compile(r"generated\s+" + _NUM + r"\s+(?:in\s+)?(?:operating\s+)?cash\s+from\s+operations", re.I),
    ],
    "free_cash_flow": [
        re.compile(r"free\s+cash\s+flow\s+(?:of|was|were)\s+" + _NUM, re.I),
        re.compile(_NUM + r"\s+(?:in\s+)?(?:levered\s+)?free\s+cash\s+flow", re.I),
        re.compile(r"generated\s+" + _NUM + r"\s+(?:in\s+)?free\s+cash\s+flow", re.I),
    ],
}


def _extract_group(m: re.Match) -> str | None:
    for g in m.groups():
        if g is not None:
            return g.strip()
    return None


_NO_SCALE_FIELDS = frozenset({"earnings_per_share", "gross_margin", "operating_margin"})


def _normalize_scale(raw: str, context: str, field: str = "") -> tuple[str, float | None]:
    """
    Augment a bare number with a scale suffix inferred from surrounding context.
    e.g. raw="21.6", context="$21.6 billion of revenues" → "21.6 billion"

    Per-share and percentage fields are never scaled — EPS of $1.96 must not
    become "1.96 billion" just because the surrounding sentence mentions billions.
    """
    raw_clean = raw.strip()
    augmented = raw_clean

    if field not in _NO_SCALE_FIELDS:
        ctx_lower = context.lower()
        if not any(s in raw_clean.lower() for s in ("billion", "million", "trillion", "b", "m", "t")):
            if "trillion" in ctx_lower:
                augmented = f"{raw_clean} trillion"
            elif "billion" in ctx_lower:
                augmented = f"{raw_clean} billion"
            elif "million" in ctx_lower:
                augmented = f"{raw_clean} million"

    return augmented, parse_number_with_scale(augmented)


def _derive_gross_margin(found: dict[str, dict]) -> dict[str, dict] | None:
    """
    Derive gross_margin = gross_profit / total_revenue when both are extracted
    but gross_margin was not stated explicitly.
    Returns a new extraction dict or None.
    """
    gp  = found.get("gross_profit", {})
    rev = found.get("total_revenue", {})
    if gp.get("status") != "extracted" or rev.get("status") != "extracted":
        return None

    gp_val  = gp.get("normalized_value")
    rev_val = rev.get("normalized_value")
    if not gp_val or not rev_val or rev_val == 0:
        return None

    margin = round((gp_val / rev_val) * 100, 4)
    if not (0 <= margin <= 100):
        return None

    conf = round(min(
        float(gp.get("confidence") or 0.0),
        float(rev.get("confidence") or 0.0),
    ) * 0.95, 3)  # slight discount for derivation

    margin_str = f"{margin:.4f}".rstrip("0").rstrip(".") + "%"

    return {
        "field_name":       "gross_margin",
        "raw_value":        margin_str,
        "normalized_value": margin,
        "confidence":       conf,
        "evidence_quote":   (
            f"Derived: gross_profit ({gp.get('raw_value')}) ÷ "
            f"total_revenue ({rev.get('raw_value')}) = {margin_str}"
        ),
        "evidence_ref":     "derived",
        "method":           "derived",
        "status":           "extracted",
        "alternatives":     None,
    }


def extract_from_transcript(pages: list[dict]) -> dict:
    """
    Pattern-based extraction for earnings call transcripts.

    Pass 1: regex patterns per field, first match wins (confidence 0.92).
    Pass 2: derivation — gross_margin from gross_profit/revenue.
    Pass 3: buybacks prose fallback.
    Missing fields go to llm_verify in the pipeline.
    """
    found: dict[str, dict] = {}

    for page in pages:
        page_num = page.get("page_num", 0)
        text = page.get("text", "") or ""
        if not text.strip():
            continue

        for field in CORE_FIELDS:
            if field in found:
                continue

            for pattern in TRANSCRIPT_PATTERNS.get(field, []):
                m = pattern.search(text)
                if not m:
                    continue

                raw_group = _extract_group(m)
                if not raw_group:
                    continue

                ctx_start = max(0, m.start() - 80)
                ctx_end   = min(len(text), m.end() + 80)
                augmented_raw, norm_val = _normalize_scale(raw_group, text[ctx_start:ctx_end], field)
                if norm_val is None:
                    continue

                ev_start = max(0, m.start() - 30)
                ev_end   = min(len(text), m.end() + 60)
                evidence = text[ev_start:ev_end].strip().replace("\n", " ")

                found[field] = {
                    "field_name":       field,
                    "raw_value":        augmented_raw,
                    "normalized_value": norm_val,
                    "confidence":       0.90,
                    "evidence_quote":   evidence[:300],
                    "evidence_ref":     f"page {page_num}",
                    "method":           "regex",
                    "status":           "extracted",
                    "alternatives":     None,
                }
                break

    # Pass 2: derive gross_margin when not explicitly stated
    if "gross_margin" not in found:
        derived = _derive_gross_margin(found)
        if derived:
            found["gross_margin"] = derived

    # Pass 3: buybacks prose fallback (no dollar amount needed)
    if "buybacks_and_dividends" not in found:
        summary = _extract_buybacks_text(pages)
        if summary:
            found["buybacks_and_dividends"] = {
                "field_name":       "buybacks_and_dividends",
                "raw_value":        summary,
                "normalized_value": None,
                "confidence":       0.80,
                "evidence_quote":   summary[:300],
                "evidence_ref":     "text summary",
                "method":           "regex",
                "status":           "extracted",
                "alternatives":     None,
            }

    # Build final output — missing fields get status "missing" (LLM will attempt them)
    extractions: dict[str, dict] = {}
    for field in CORE_FIELDS:
        extractions[field] = found.get(field, {
            "field_name":       field,
            "raw_value":        None,
            "normalized_value": None,
            "confidence":       0.0,
            "evidence_quote":   None,
            "evidence_ref":     None,
            "method":           None,
            "status":           "missing",
            "alternatives":     None,
        })

    return {
        "extractions":  extractions,
        "company_name": infer_company(pages),
        "quarter":      infer_quarter(pages),
    }


def _extract_buybacks_text(pages: list[dict]) -> str | None:
    """Prose fallback — return a text summary when no dollar amount is parseable."""
    patterns = [
        re.compile(r"(?:returned?|repurchased?|distributed?)\s+.{0,80}(?:stock|shareholders?|capital)", re.I),
        re.compile(r"(?:share\s+)?(?:buyback|repurchase)\s+.{0,80}(?:billion|million|quarter)", re.I),
        re.compile(r"dividends?\s+of\s+.{0,60}(?:billion|million|per\s+share)", re.I),
    ]
    for page in pages:
        text = page.get("text", "") or ""
        for p in patterns:
            m = p.search(text)
            if m:
                return m.group(0).strip()[:200]
    return None
