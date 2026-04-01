"""
Sector detection — keyword heuristic, no LLM.

Scans the first several pages of a document for industry-specific terminology
and returns a sector tag. The tag is used downstream to:
  - Determine which universal fields are genuinely not applicable
  - Guide the LLM supplemental extraction pass toward relevant metrics
  - Apply sector-aware thresholds in the investor score

Returns one of: "financial" | "technology" | "energy" | "general"
"""

from __future__ import annotations

_SECTOR_HINTS: dict[str, list[str]] = {
    "financial": [
        "net interest income",
        "net interest margin",
        "nim",
        "cet1",
        "rotce",
        "return on tangible common equity",
        "efficiency ratio",
        "loan loss",
        "provision for credit losses",
        "allowance for credit losses",
        "non-interest income",
        "non-interest expense",
        "tier 1 capital",
        "tier1 capital",
        "risk-weighted assets",
        "net charge-offs",
        "deposits",
        "loans and leases",
        "investment banking",
        "wealth management",
        "trading revenue",
        "insurance premiums",
        "underwriting",
        "book value per share",
        "tangible book value",
    ],
    "technology": [
        "cloud revenue",
        "software as a service",
        "saas",
        "annual recurring revenue",
        "arr",
        "monthly active users",
        "mau",
        "daily active users",
        "dau",
        "developer",
        "platform",
        "subscription revenue",
        "research and development expense",
        "r&d expense",
        "data center",
        "artificial intelligence",
        "machine learning",
    ],
    "energy": [
        "barrels of oil",
        "boe",
        "upstream",
        "downstream",
        "refining",
        "natural gas",
        "crude oil",
        "production volumes",
        "reserve replacement",
        "lifting cost",
        "finding and development",
        "pipeline",
        "lng",
    ],
}

# Minimum number of distinct keyword hits to declare a sector match.
# Prevents a single incidental mention from mis-classifying a document.
_MIN_HITS = 2


def detect_sector(pages: list[dict]) -> str:
    """
    Classify the document's industry sector from page text.

    Scans up to the first 10 pages (sufficient for any earnings document header
    and opening remarks). Counts keyword hits per sector and returns the sector
    with the most hits, provided it clears the minimum-hit threshold.

    Args:
        pages: list of page dicts with at least a "text" key.

    Returns:
        One of "financial", "technology", "energy", or "general".
    """
    scan_pages = pages[:10]
    combined = "\n".join(
        (p.get("text") or "").lower() for p in scan_pages
    )

    scores: dict[str, int] = {}
    for sector, keywords in _SECTOR_HINTS.items():
        hits = sum(1 for kw in keywords if kw in combined)
        if hits >= _MIN_HITS:
            scores[sector] = hits

    if not scores:
        return "general"

    return max(scores, key=lambda s: scores[s])
