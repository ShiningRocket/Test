"""
Rule-based investor score computation.

Design: explainable, no LLM required. Score is derived from:
  1. Revenue YoY direction (positive/negative language cues in text)
  2. Net income YoY direction
  3. Operating income / margin direction
  4. Management tone (positive/negative language in opening remarks)
  5. Guidance language (if present)

Output labels: Strong | Positive | Neutral | Negative | Weak
"""

from __future__ import annotations

import re

POSITIVE_WORDS = [
    "strong", "excellent", "outstanding", "robust", "solid", "record",
    "growth", "increased", "grew", "improved", "expansion", "positive",
    "exceeded", "beat", "ahead", "momentum", "accelerat",
]

NEGATIVE_WORDS = [
    "decline", "declin", "decreased", "fell", "challeng", "headwind",
    "miss", "disappointing", "weak", "difficult", "pressur", "contraction",
    "lower", "down", "slowdown", "uncertainty",
]

# High-signal phrases that should immediately shift the score ±1
# These are exact management statements that override the word-count heuristic.
EXPLICIT_POSITIVE_PHRASES = [
    re.compile(r"it\s+was\s+a\s+strong\s+(?:quarter|year|period)", re.I),
    re.compile(r"strong\s+(?:quarter|results?|performance|earnings?)", re.I),
    re.compile(r"excellent\s+(?:quarter|results?|performance)", re.I),
    re.compile(r"record\s+(?:revenue|quarter|results?|earnings?)", re.I),
    re.compile(r"positive\s+operating\s+leverage", re.I),
    re.compile(r"expenses?\s+(?:declined?|fell|down|decreased?|lower)\b", re.I),
    re.compile(r"(?:continued|strong)\s+momentum", re.I),
    re.compile(r"(?:beat|exceeded)\s+(?:expectations?|consensus|estimates?)", re.I),
    re.compile(r"we\s+(?:delivered|reported)\s+(?:strong|solid|robust|record)", re.I),
    re.compile(r"across\s+all\s+(?:five|four|three|our)\s+(?:businesses?|segments?|divisions?)", re.I),
]

EXPLICIT_NEGATIVE_PHRASES = [
    re.compile(r"(?:difficult|challenging)\s+(?:quarter|environment|conditions|period)", re.I),
    re.compile(r"(?:missed?|fell\s+short\s+of)\s+(?:expectations?|consensus|estimates?)", re.I),
    re.compile(r"below\s+(?:expectations?|consensus|estimates?)", re.I),
    re.compile(r"significant\s+(?:headwinds?|pressures?|challenges?)", re.I),
    re.compile(r"we\s+are\s+(?:concerned|cautious|uncertain)", re.I),
    re.compile(r"disappointing\s+(?:quarter|results?|performance)", re.I),
]

YOY_UP_PATTERNS = [
    re.compile(r"(?:revenues?|income|earnings|eps)\s+(?:increased?|grew|up|rose)\s+(?:\d+%|\d+\s*percent)", re.I),
    re.compile(r"up\s+\d+\s*(?:%|percent)\s+(?:year[- ]over[- ]year|yoy)", re.I),
    re.compile(r"\+\d+(?:\.\d+)?%\s+(?:yoy|year[- ]over[- ]year)", re.I),
    re.compile(r"increased?\s+\d+\s*(?:%|percent)\s+(?:from|vs\.?)", re.I),
    re.compile(r"grew\s+\d+\s*(?:%|percent)\s+(?:from|vs\.?|year)", re.I),
]

YOY_DOWN_PATTERNS = [
    re.compile(r"(?:revenues?|income|earnings|eps)\s+(?:decreased?|declined?|fell|down)\s+(?:\d+%|\d+\s*percent)", re.I),
    re.compile(r"down\s+\d+\s*(?:%|percent)\s+(?:year[- ]over[- ]year|yoy)", re.I),
    re.compile(r"-\d+(?:\.\d+)?%\s+(?:yoy|year[- ]over[- ]year)", re.I),
    re.compile(r"decreased?\s+\d+\s*(?:%|percent)\s+(?:from|vs\.?)", re.I),
    re.compile(r"\(\d+\)\s*%\s*(?:yoy|year[- ]over[- ]year)", re.I),  # "(11)% YoY"
]

GUIDANCE_UP = [re.compile(p, re.I) for p in [
    r"rais(?:ing|ed)\s+(?:full[- ]year\s+)?guidance",
    r"rais(?:ing|ed)\s+(?:our\s+)?(?:revenue|income|eps)\s+(?:forecast|outlook|target)",
    r"increas(?:ing|ed)\s+(?:full[- ]year\s+)?guidance",
]]

GUIDANCE_DOWN = [re.compile(p, re.I) for p in [
    r"lower(?:ing|ed)\s+(?:full[- ]year\s+)?guidance",
    r"reduc(?:ing|ed)\s+(?:our\s+)?(?:revenue|income|eps)\s+(?:forecast|outlook|target)",
    r"(?:cautious|uncertain)\s+outlook",
]]


def _count_positive_words(text: str) -> int:
    tl = text.lower()
    return sum(1 for w in POSITIVE_WORDS if w in tl)


def _count_negative_words(text: str) -> int:
    tl = text.lower()
    return sum(1 for w in NEGATIVE_WORDS if w in tl)


def _detect_explicit_tone(text: str) -> tuple[int, list[str]]:
    """
    Detect high-signal explicit tone phrases.
    Returns (delta, reasons_list).  delta is capped at ±2.
    """
    reasons: list[str] = []
    pos = sum(1 for p in EXPLICIT_POSITIVE_PHRASES if p.search(text))
    neg = sum(1 for p in EXPLICIT_NEGATIVE_PHRASES if p.search(text))
    delta = min(pos, 2) - min(neg, 2)
    if delta > 0:
        reasons.append("management explicitly describes the quarter positively")
    elif delta < 0:
        reasons.append("management explicitly flags challenges or disappointment")
    return delta, reasons


def _detect_yoy(text: str) -> str:
    """Returns 'up', 'down', or 'neutral'."""
    ups = sum(1 for p in YOY_UP_PATTERNS if p.search(text))
    downs = sum(1 for p in YOY_DOWN_PATTERNS if p.search(text))
    if ups > downs:
        return "up"
    if downs > ups:
        return "down"
    return "neutral"


def _detect_guidance(text: str) -> str:
    """Returns 'up', 'down', or 'neutral'."""
    ups = sum(1 for p in GUIDANCE_UP if p.search(text))
    downs = sum(1 for p in GUIDANCE_DOWN if p.search(text))
    if ups > downs:
        return "up"
    if downs > ups:
        return "down"
    return "neutral"


# Regex to extract the YoY % token from a table-evidence string like
# "Total revenues | 25,500 | ... | 22,496 | -12%"
_YOY_TOKEN_RE = re.compile(
    r"(?:^|[\s\|])"
    r"([+\-]\d+(?:\.\d+)?\s*%"        # signed %: "-12%", "+3%"
    r"|\(\d+(?:\.\d+)?\)\s*%"         # parenthetical: "(11)%"
    r"|n/a|nm)"                        # not meaningful
    r"(?:\s*$|[\s\|])",
    re.I,
)

# Human-readable labels for fields used in rationale sentences
_FIELD_LABEL = {
    "total_revenue":        "revenue",
    "net_income":           "net income",
    "operating_income":     "operating income",
    "gross_margin":         "gross margin",
    "earnings_per_share":   "EPS",
    "operating_expenses":   "operating expenses",
    "free_cash_flow":       "free cash flow",
    "operating_cash_flow":  "operating cash flow",
    "gross_profit":         "gross profit",
}

# These fields are used as primary scoring signals
_SCORE_FIELDS = [
    "total_revenue", "net_income", "operating_income",
    "earnings_per_share", "operating_cash_flow", "free_cash_flow",
]


def _extract_field_yoy(extractions: list[dict]) -> dict[str, str]:
    """
    Parse YoY-change tokens from table evidence quotes.

    Returns a dict mapping field_name → yoy_token (e.g. "-12%", "+3%").
    Only works when the extraction method is "table" or "text" and the
    evidence quote is in the standard multi-column format "... | value | yoy%".
    """
    result: dict[str, str] = {}
    for ex in extractions:
        quote = ex.get("evidence_quote") or ""
        if "|" not in quote:
            continue
        m = _YOY_TOKEN_RE.search(quote)
        if m:
            result[ex["field_name"]] = m.group(1).strip()
    return result


def _yoy_direction(token: str) -> str:
    """Return 'up', 'down', or 'neutral' from a YoY token like '-12%' or '(3)%'."""
    t = token.lower().strip()
    if t.startswith("+") or (t[0].isdigit() and not t.startswith("(")):
        return "up"
    if t.startswith("-") or t.startswith("("):
        return "down"
    return "neutral"


def compute_score(
    full_text: str,
    extractions: list[dict],
    supplemental: list[dict] | None = None,
    sector: str = "general",
) -> tuple[str, int, str]:
    """
    Compute an investor score from document text + extractions.

    Scoring inputs (in priority order):
      0. Explicit management phrases  ("it was a strong quarter", "positive operating leverage")
      1. Field-level YoY signals      extracted directly from table evidence quotes
      2. YoY direction text patterns  fallback for transcripts without table evidence
      3. Word-count tone balance       only when no explicit phrase fired
      4. Guidance language             (raised / lowered guidance)
      5. Margin level signal           from extracted gross_margin / operating_margin values
      6. Supplemental sector signals   RoTCE / efficiency ratio for financial sector, etc.

    Returns: (score_label, score_numeric_0_to_100, score_rationale)
      label:   "Strong" | "Positive" | "Neutral" | "Negative" | "Weak"
      numeric: 0–100 mapped from internal signal score
               Strong=85, Positive=65, Neutral=50, Negative=35, Weak=15
    """
    reasons: list[str] = []
    score = 0

    # 0. Explicit high-signal phrase detection — analysed on full text
    explicit_delta, explicit_reasons = _detect_explicit_tone(full_text)
    score += explicit_delta
    reasons.extend(explicit_reasons)

    # 1. Field-level YoY signals from table evidence quotes (prepared reports)
    field_yoy = _extract_field_yoy(extractions)
    yoy_reasons: list[str] = []
    yoy_delta = 0
    for field in _SCORE_FIELDS:
        token = field_yoy.get(field)
        if not token:
            continue
        direction = _yoy_direction(token)
        label = _FIELD_LABEL.get(field, field)
        if direction == "up":
            yoy_delta += 1
            yoy_reasons.append(f"{label} {token} YoY")
        elif direction == "down":
            yoy_delta -= 1
            yoy_reasons.append(f"{label} {token} YoY")

    if yoy_delta != 0 or yoy_reasons:
        score += (1 if yoy_delta > 0 else -1 if yoy_delta < 0 else 0)
        reasons.extend(yoy_reasons)
    else:
        # 1b. Fallback: YoY direction from generic text patterns (transcripts)
        yoy = _detect_yoy(full_text)
        if yoy == "up":
            score += 1
            reasons.append("metrics indicate year-over-year improvement")
        elif yoy == "down":
            score -= 1
            reasons.append("metrics indicate year-over-year decline")

    # 2. Management tone from word-count imbalance
    #    Only apply this signal if explicit phrases did not already fire,
    #    to avoid double-counting the same document sentiment.
    if explicit_delta == 0:
        pos_words = _count_positive_words(full_text)
        neg_words = _count_negative_words(full_text)
        if pos_words >= neg_words + 5:
            score += 1
            reasons.append("management language is predominantly positive")
        elif neg_words >= pos_words + 5:
            score -= 1
            reasons.append("management language reflects challenges")

    # 3. Guidance
    guidance = _detect_guidance(full_text)
    if guidance == "up":
        score += 1
        reasons.append("guidance raised")
    elif guidance == "down":
        score -= 1
        reasons.append("guidance lowered or cautious")

    # 4. Margin signals from extracted numeric values
    def _get(field: str) -> float | None:
        return next(
            (ex.get("normalized_value") for ex in extractions
             if ex.get("field_name") == field and ex.get("status") == "extracted"),
            None,
        )

    gross_margin = _get("gross_margin")
    operating_margin = _get("operating_margin")
    operating_income = _get("operating_income")
    free_cash_flow = _get("free_cash_flow")

    if gross_margin is not None and gross_margin > 0:
        if gross_margin >= 25:
            score += 1
            reasons.append(f"gross margin of {gross_margin:.1f}% is healthy")
        elif gross_margin < 10:
            score -= 1
            reasons.append(f"gross margin of {gross_margin:.1f}% is under pressure")

    if operating_margin is not None:
        if operating_margin >= 15:
            score += 1
            reasons.append(f"operating margin of {operating_margin:.1f}% is strong")
        elif operating_margin < 0:
            score -= 1
            reasons.append(f"operating margin of {operating_margin:.1f}% is negative")

    if free_cash_flow is not None and free_cash_flow > 0:
        reasons.append("positive free cash flow")
    elif free_cash_flow is not None and free_cash_flow < 0:
        score -= 1
        reasons.append("negative free cash flow")
    elif operating_income is not None and operating_income > 0:
        reasons.append("positive operating income")

    # 5. Supplemental sector-specific signals
    if supplemental:
        def _get_supp(name: str) -> float | None:
            for s in supplemental:
                if s.get("field_name") == name and s.get("status") == "extracted":
                    v = s.get("normalized_value")
                    return float(v) if isinstance(v, (int, float)) else None
            return None

        if sector == "financial":
            rotce = _get_supp("return_on_tangible_common_equity") or _get_supp("rotce")
            efficiency = _get_supp("efficiency_ratio")
            nim = _get_supp("net_interest_margin") or _get_supp("nim")
            cet1 = _get_supp("cet1_ratio")

            if rotce is not None:
                if rotce >= 12:
                    score += 1
                    reasons.append(f"RoTCE of {rotce:.1f}% is healthy for a financial firm")
                elif rotce < 8:
                    score -= 1
                    reasons.append(f"RoTCE of {rotce:.1f}% is below typical expectations")

            if efficiency is not None:
                if efficiency < 60:
                    score += 1
                    reasons.append(f"efficiency ratio of {efficiency:.1f}% is strong (lower is better)")
                elif efficiency > 70:
                    score -= 1
                    reasons.append(f"efficiency ratio of {efficiency:.1f}% indicates high cost base")

            if nim is not None and nim > 0:
                reasons.append(f"net interest margin of {nim:.2f}%")

            if cet1 is not None:
                if cet1 >= 13:
                    reasons.append(f"CET1 ratio of {cet1:.1f}% indicates strong capital position")
                elif cet1 < 10:
                    score -= 1
                    reasons.append(f"CET1 ratio of {cet1:.1f}% is below typical regulatory comfort")

        elif sector == "technology":
            arr = _get_supp("annual_recurring_revenue")
            rnd = _get_supp("research_and_development_expense")
            cloud_rev = _get_supp("cloud_revenue")

            if cloud_rev is not None and cloud_rev > 0:
                reasons.append("cloud revenue present")
            if arr is not None and arr > 0:
                reasons.append(f"ARR of {arr:,.0f}")
            if rnd is not None and rnd > 0:
                reasons.append("R&D investment present")

        elif sector == "energy":
            ebitda = _get_supp("ebitda")
            capex  = _get_supp("capital_expenditures")

            if ebitda is not None and ebitda > 0:
                reasons.append(f"positive EBITDA")
            if capex is not None and capex > 0:
                reasons.append("capital expenditure reported")

    # Map internal signal score → label + 0-100 numeric
    if score >= 2:
        label, numeric = "Strong",   85
    elif score == 1:
        label, numeric = "Positive", 65
    elif score == 0:
        label, numeric = "Neutral",  50
    elif score == -1:
        label, numeric = "Negative", 35
    else:
        label, numeric = "Weak",     15

    rationale = "; ".join(reasons) if reasons else "insufficient signal to determine direction"
    return label, numeric, rationale
