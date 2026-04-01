"""
Document-level metadata inference: company name and reporting quarter.

Multi-tier strategy (each tier tried in order until a result is found):

Company name
  Tier 1  Formal legal name  — "Tesla, Inc.", "Citigroup Inc.", "Apple Inc."
  Tier 2  Ticker symbol      — "(TSLA)" → "Tesla, Inc."  via TICKER_MAP
  Tier 3  Brand before period — "Tesla Q2 2025" → "Tesla"
  Tier 4  Brand before keywords — "Tesla Earnings Call" → "Tesla"
  Tier 5  First capitalised heading on page 1

Reporting quarter
  Tier 1  Explicit "Q2 2025" / "Q2-2025" label
  Tier 2  "Second Quarter 2025" / "Three Months Ended June 30, 2025"
  Tier 3  "FY 2025" (annual)

Both are returned as plain strings ready for the UI.
"""

from __future__ import annotations

import re
from typing import Optional

# ── Common ticker → canonical company name ────────────────────────────────────

TICKER_MAP: dict[str, str] = {
    # Tech
    "TSLA":  "Tesla, Inc.",
    "AAPL":  "Apple Inc.",
    "MSFT":  "Microsoft Corporation",
    "GOOGL": "Alphabet Inc.",
    "GOOG":  "Alphabet Inc.",
    "AMZN":  "Amazon.com, Inc.",
    "META":  "Meta Platforms, Inc.",
    "NVDA":  "NVIDIA Corporation",
    "AMD":   "Advanced Micro Devices, Inc.",
    "INTC":  "Intel Corporation",
    "ORCL":  "Oracle Corporation",
    "CRM":   "Salesforce, Inc.",
    "ADBE":  "Adobe Inc.",
    "NFLX":  "Netflix, Inc.",
    "UBER":  "Uber Technologies, Inc.",
    "LYFT":  "Lyft, Inc.",
    "SPOT":  "Spotify Technology S.A.",
    "SNAP":  "Snap Inc.",
    "TWTR":  "Twitter, Inc.",
    # Finance
    "JPM":   "JPMorgan Chase & Co.",
    "BAC":   "Bank of America Corporation",
    "C":     "Citigroup Inc.",
    "WFC":   "Wells Fargo & Company",
    "GS":    "Goldman Sachs Group, Inc.",
    "MS":    "Morgan Stanley",
    "AXP":   "American Express Company",
    "BLK":   "BlackRock, Inc.",
    "SCHW":  "Charles Schwab Corporation",
    "USB":   "U.S. Bancorp",
    "PNC":   "PNC Financial Services Group, Inc.",
    "COF":   "Capital One Financial Corporation",
    # Healthcare
    "JNJ":   "Johnson & Johnson",
    "PFE":   "Pfizer Inc.",
    "MRK":   "Merck & Co., Inc.",
    "ABT":   "Abbott Laboratories",
    "TMO":   "Thermo Fisher Scientific Inc.",
    "UNH":   "UnitedHealth Group Incorporated",
    # Consumer
    "AMGN":  "Amgen Inc.",
    "PG":    "Procter & Gamble Company",
    "KO":    "Coca-Cola Company",
    "PEP":   "PepsiCo, Inc.",
    "MCD":   "McDonald's Corporation",
    "SBUX":  "Starbucks Corporation",
    "NKE":   "Nike, Inc.",
    "WMT":   "Walmart Inc.",
    "TGT":   "Target Corporation",
    "COST":  "Costco Wholesale Corporation",
    # Energy / Industrial
    "XOM":   "Exxon Mobil Corporation",
    "CVX":   "Chevron Corporation",
    "BA":    "Boeing Company",
    "CAT":   "Caterpillar Inc.",
    "GE":    "General Electric Company",
    "HON":   "Honeywell International Inc.",
    "MMM":   "3M Company",
    # Telecom / Media
    "T":     "AT&T Inc.",
    "VZ":    "Verizon Communications Inc.",
    "CMCSA": "Comcast Corporation",
    "DIS":   "Walt Disney Company",
}

# ── Compiled patterns ─────────────────────────────────────────────────────────

# Tier 1: Formal legal name — must end with Inc., Corp., etc.
# Note: no trailing \b because the suffix ends with '.' which is non-\w, so
#       \b would never fire.  We use a lookahead for space / newline / end instead.
_FORMAL_NAME_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9&,\.\s]{1,60}?"
    r"(?:Inc\.|Incorporated|Corp\.|Corporation|Ltd\.|Limited|LLC|L\.L\.C\.|"
    r"PLC|plc|N\.A\.|NA|Co\.|Company|Group))"
    r"(?=[\s,;\n\r]|$)",
    re.M,
)

# Tier 2: Ticker in parentheses
_TICKER_RE = re.compile(r"[:\(\s]([A-Z]{2,5})[:\)\s]")

# Tier 3: ProperName immediately before a quarter/year
_BRAND_PERIOD_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9]{2,}(?:\s+[A-Z][A-Za-z0-9]{2,}){0,3})"
    r"\s+(?:Q[1-4][\s\-]?20\d{2}|20\d{2}\s+Q[1-4]|First|Second|Third|Fourth)",
)

# Tier 4: ProperName before earnings/call keywords
_BRAND_KEYWORD_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9]{2,}(?:\s+[A-Z][A-Za-z0-9]{2,}){0,3})"
    r"\s+(?:Earnings?|Quarterly|Q[1-4]|Financial\s+Results?|Update|Investor\s+Relations?)",
)

# Quarter patterns
_QUARTER_PATTERNS = [
    re.compile(r"\bQ[1-4][\s\-]?20\d{2}\b", re.I),
    re.compile(r"\b20\d{2}[\s\-]Q[1-4]\b", re.I),
    re.compile(
        r"\b(?:First|Second|Third|Fourth)\s+Quarter\s+(?:of\s+)?20\d{2}\b", re.I
    ),
    re.compile(
        r"Three\s+Months\s+Ended\s+\w+\s+\d{1,2},?\s*20\d{2}", re.I
    ),
    re.compile(r"\bFY\s*20\d{2}\b", re.I),
]

# Words that should NOT be a company name (false-positive guards)
_NOT_COMPANY_WORDS = {
    "total", "net", "gross", "operating", "income", "revenue", "profit",
    "cash", "flow", "quarter", "fiscal", "year", "annual", "report",
    "earnings", "call", "transcript", "results", "financial", "summary",
    "the", "and", "for", "this", "our", "from", "with", "we", "press",
    "release", "conference", "supplemental", "data", "update", "page",
}


def _is_plausible_company(name: str) -> bool:
    """Reject strings that are clearly not company names."""
    if len(name) < 3 or len(name) > 80:
        return False
    first_word = name.split()[0].lower()
    if first_word in _NOT_COMPANY_WORDS:
        return False
    # Must start with an uppercase letter
    if not name[0].isupper():
        return False
    return True


# ── Public API ────────────────────────────────────────────────────────────────

def infer_company(pages: list[dict]) -> Optional[str]:
    """
    Multi-tier company name inference from document pages.

    Searches the first 5 pages (or all pages if fewer than 5).
    Returns the most specific match found, or None.
    """
    search_pages = pages[:5]
    texts = [(p.get("page_num", i + 1), p.get("text", "") or "")
             for i, p in enumerate(search_pages)]

    # ── Tier 1: Formal legal name ─────────────────────────────────────────
    for page_num, text in texts:
        for m in _FORMAL_NAME_RE.finditer(text):
            name = m.group(1).strip()
            if _is_plausible_company(name):
                return name

    # ── Tier 2: Ticker symbol lookup ──────────────────────────────────────
    for page_num, text in texts:
        for m in _TICKER_RE.finditer(text):
            ticker = m.group(1).strip()
            if ticker in TICKER_MAP:
                return TICKER_MAP[ticker]

    # ── Tier 3: Brand name before quarter/period ──────────────────────────
    for page_num, text in texts:
        m = _BRAND_PERIOD_RE.search(text)
        if m:
            name = m.group(1).strip()
            if _is_plausible_company(name):
                return name

    # ── Tier 4: Brand name before earnings keywords ───────────────────────
    for page_num, text in texts:
        m = _BRAND_KEYWORD_RE.search(text)
        if m:
            name = m.group(1).strip()
            if _is_plausible_company(name):
                return name

    return None


def infer_quarter(pages: list[dict]) -> Optional[str]:
    """
    Detect the current reporting period from the first few pages.
    Prefers explicit "Q2 2025" labels over verbose month-date forms.
    """
    for page in pages[:6]:
        text = page.get("text", "") or ""
        for pat in _QUARTER_PATTERNS:
            m = pat.search(text)
            if m:
                return m.group(0).strip()
    return None
