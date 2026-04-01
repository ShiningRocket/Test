"""
Prepared Report extractor (Table-First path).

Design principle: locate financial summary tables, map row labels to
standard fields using alias matching, prefer GAAP rows.

Three accuracy rules enforced here:

1. MOST-RECENT COLUMN SELECTION
   Financial summary tables (e.g. Tesla's 5-quarter trailing history) list
   multiple periods left-to-right, oldest first.  We parse every column-header
   cell for a recognisable period (Q2-2025, 2025, June 30 2025, …), find the
   column with the MAXIMUM (most recent) date, and extract values from that
   column only.

2. ALIAS MATCHING WITH WORD-BOUNDARY GUARD
   "revenues" must NOT match "total automotive revenues".
   Every alias is checked with a startswith-or-exact rule so that sub-items
   (e.g. automotive revenues, energy revenues) are never mistaken for the
   consolidated total.

3. TABLE SCALE DETECTION
   Bare numbers in financial tables often have no unit suffix (e.g. "22,496"
   means $22,496 million).  The page text is scanned for phrases like
   "(in millions)" and the detected multiplier is applied to every bare cell.
   Small per-share values are protected by a 1 000-unit guard.

Confidence: 0.98 for exact GAAP table match; 0.82 for non-GAAP fallback.
No LLM is used in this module.
"""

from __future__ import annotations

import re
from typing import Optional

from app.services.normalize import parse_number_with_scale
from app.services.meta_inference import infer_company, infer_quarter

# ── Core field list (must match pipeline_service.CORE_FIELDS exactly) ─────────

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

# ── Alias maps ────────────────────────────────────────────────────────────────
# Rules:
#  • Most-specific (GAAP-labelled) aliases come FIRST so that when two rows
#    both match, the GAAP row's candidate appears earlier in the list.
#  • Aliases use startswith matching — "revenues" will NOT match
#    "total automotive revenues" (see _row_matches_alias below).

FIELD_ALIASES: dict[str, list[str]] = {
    "total_revenue": [
        "total revenues",           # Tesla
        "total revenue",
        "total net revenues",
        "total net revenue",
        "net revenues",             # Citi and banks
        "net revenue",
        "total net sales",          # retail / consumer companies
        "net sales",
        "total sales",
        "revenues",                 # standalone label
        "revenue",
    ],
    "gross_profit": [
        "total gross profit",
        "gross profit",
    ],
    "earnings_per_share": [
        "eps attributable to common stockholders, diluted (gaap)",
        "net income attributable to common stockholders per share, diluted (gaap)",
        "diluted eps (gaap)",
        "eps - diluted (gaap)",
        "earnings per share, diluted (gaap)",
        "diluted net income per share (gaap)",
        "diluted earnings per share (gaap)",
        "eps - diluted",
        "diluted eps",
        "diluted earnings per share",
        "earnings per share - diluted",
        "earnings per diluted share",
        "net income per share - diluted",
        "net income per diluted share",
        "earnings per share",
    ],
    "net_income": [
        "net income attributable to common stockholders (gaap)",
        "net income attributable to stockholders (gaap)",
        "net income (gaap)",
        "net income attributable to common stockholders",
        "net income attributable to stockholders",
        "net income",
        "net earnings attributable to stockholders",
        "net earnings attributable to common shareholders",
        "net earnings",
        "net profit",                # used in non-US filings
        "profit after tax",
        "profit for the period",
    ],
    "operating_income": [
        "income from operations (gaap)",
        "income from operations",
        "operating income (gaap)",
        "operating income",
        "total operating income",
        "operating profit (gaap)",
        "operating profit",
        "ebit (gaap)",
        "ebit",
        "earnings before interest and taxes",
    ],
    "operating_margin": [
        "gaap operating margin",
        "operating margin (gaap)",
        "total gaap operating margin",
        "operating income margin (gaap)",
        "operating income margin",
        "operating margin",
        "income from operations as a % of revenues",
        "income from operations as a percentage",
        "ebit margin",
    ],
    "gross_margin": [
        "total gaap gross margin",
        "gaap gross margin",
        "gross margin (gaap)",
        "gross margin",
        "gross profit margin",
    ],
    "operating_expenses": [
        "total operating expenses",
        "total costs and operating expenses",
        "total costs and expenses",
        "total operating costs and expenses",
        "total costs, expenses and other",
        "operating expenses",
        "total expenses",
        "costs and expenses",
        "operating costs and expenses",
    ],
    "buybacks_and_dividends": [
        "repurchase of common stock",
        "repurchases of common stock",
        "payments for repurchases of common stock",
        "payments for repurchase of common stock",
        "common stock repurchases",
        "common stock repurchase",
        "share repurchases",
        "share repurchase",
        "total capital returned to shareholders",
        "total capital returned to stockholders",
        "capital returned to shareholders",
        "capital returned to stockholders",
        "total capital return to shareholders",
        "total capital return",
        "capital return to shareholders",
        "capital return",
        "dividends and share repurchases",
        "dividends and repurchases",
        "dividends paid",
        "buybacks and dividends",
        "buyback",
    ],
    "operating_cash_flow": [
        "net cash provided by operating activities",
        "cash provided by operating activities",
        "cash flows from operating activities",
        "net cash from operating activities",
        "operating cash flow",
        "operating activities",
    ],
    "free_cash_flow": [
        "free cash flow",
        "levered free cash flow",
    ],
}

NON_GAAP_MARKERS = ["non-gaap", "adjusted", "ex-", "excluding", "(non-gaap)"]

# Fields that are *inherently* non-GAAP by industry convention (e.g. Free Cash
# Flow is always defined outside GAAP as OCF − capex).  A "(non-GAAP)" label on
# these rows reflects standard practice, NOT a company-specific adjustment, so
# we must NOT apply the 0.82 confidence penalty that would otherwise trigger.
_INHERENTLY_NON_GAAP_FIELDS: frozenset[str] = frozenset({"free_cash_flow"})


# ── Alias matching (word-boundary aware, returns alias index) ─────────────────

def _row_match_alias_idx(row_label: str, aliases: list[str]) -> int:
    """
    Return the index of the first matching alias (lower index = more specific),
    or -1 if no alias matches.

    Matching rules applied to both the raw label and a parenthetical-stripped
    version (e.g. "Total revenues (GAAP)" → "total revenues"):
      1. Exact match.
      2. Label STARTS WITH alias followed by a non-alpha boundary character
         (space, comma, opening parenthesis, …).

    Returning the alias index enables the caller to use alias specificity as a
    tie-breaker: alias[0] ("net income attributable to common stockholders
    (gaap)") beats alias[5] ("net income") when both match different table rows.
    """
    lower = row_label.lower().strip()
    clean = re.sub(r"\s*[\(\[].*?[\)\]]\s*$", "", lower).strip()

    for idx, alias in enumerate(aliases):
        for label in (lower, clean):
            if label == alias:
                return idx
            if label.startswith(alias):
                rest = label[len(alias):]
                if not rest or (not rest[0].isalpha() and rest[0] not in ("-", "_")):
                    return idx
    return -1


def _is_non_gaap(row_label: str) -> bool:
    lower = row_label.lower()
    return any(m in lower for m in NON_GAAP_MARKERS)


# ── Table-scale detection ─────────────────────────────────────────────────────

_SCALE_BILLIONS_RE = re.compile(
    r"\bin\s+(?:USD\s+)?billions?\b"
    r"|\(in\s+billions?\)"
    r"|\$\s*in\s+billions?\b",
    re.I,
)
_SCALE_MILLIONS_RE = re.compile(
    r"\bin\s+(?:USD\s+)?millions?\b"
    r"|\(in\s+millions?\)"
    r"|\$\s*in\s+millions?\b"
    r"|\bmillions?\s+of\s+(?:USD|dollars?)\b"
    r"|\(amounts?\s+in\s+millions?\)",
    re.I,
)
_SCALE_THOUSANDS_RE = re.compile(
    r"\bin\s+(?:USD\s+)?thousands?\b"
    r"|\(in\s+thousands?\)",
    re.I,
)


def _detect_table_scale(page_text: str) -> float:
    """
    Detect "(in millions)" / "(in billions)" notes in the page.
    Returns the float multiplier to apply to bare cell numbers.
    """
    if _SCALE_BILLIONS_RE.search(page_text):
        return 1_000_000_000.0
    if _SCALE_MILLIONS_RE.search(page_text):
        return 1_000_000.0
    if _SCALE_THOUSANDS_RE.search(page_text):
        return 1_000.0
    return 1.0


# ── Period parsing for column headers ────────────────────────────────────────

_MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4,
    "may": 5, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _parse_cell_as_period(text: str) -> Optional[tuple[int, int]]:
    """
    Try to extract a comparable (year, sub-period) tuple from a header cell.

    Supported formats:
      "Q2-2025", "Q2 2025"          → (2025, 2)   [quarter as sub-period]
      "2025", "FY 2025"             → (2025, 0)
      "June 30, 2025", "Jun. 2025"  → (2025, 6)
      "Mar 31 2025"                 → (2025, 3)

    Returns None for cells that are not recognisable time periods.
    Higher tuple = more recent (suitable for max() comparison).
    """
    # Normalise whitespace so multi-line pdfplumber cells ("Three Months\nEnded June 30, 2025")
    # are handled correctly by the fullmatch patterns below.
    text = re.sub(r"\s+", " ", text.strip())

    # "Q2-2025", "Q2 2025", "Q2/2025"
    m = re.fullmatch(r"Q([1-4])[\s\-/]*(\d{4})", text, re.I)
    if m:
        return int(m.group(2)), int(m.group(1))

    # Bare year or "FY 2025"
    m = re.fullmatch(r"(?:FY\s*)?(\d{4})", text, re.I)
    if m:
        year = int(m.group(1))
        if 2000 <= year <= 2040:
            return year, 0

    # "June 30, 2025", "Jun. 2025", "Mar 31 2025"
    m = re.search(r"(\w{3})[a-z.]*\s*(?:\d{1,2},?\s*)?(\d{4})", text, re.I)
    if m:
        mon_key = m.group(1)[:3].lower()
        year = int(m.group(2))
        if mon_key in _MONTH_MAP and 2000 <= year <= 2040:
            return year, _MONTH_MAP[mon_key]

    return None


# ── Column header resolution ──────────────────────────────────────────────────

def _find_reporting_column(table: list[list]) -> Optional[int]:
    """
    Scan the first 8 rows of a table for a header row whose cells contain
    recognisable time periods (years, quarters, month-year dates).

    Returns the column index of the MOST RECENT period found.
    Returns None when no date headers are detectable.

    This correctly handles:
      • Tesla's 5-quarter trailing table  (Q2-2024 | Q3-2024 | … | Q2-2025 | YoY%)
        → returns the "Q2-2025" column (rightmost data column).
      • Standard two-column comparison   (2024 | 2025) or (2025 | 2024)
        → returns the column whose year number is largest.
    """
    for row in table[:8]:
        if not row:
            continue

        period_cols: list[tuple[int, tuple[int, int]]] = []
        for col_idx, cell in enumerate(row):
            if col_idx == 0 or not cell:    # skip the row-label column
                continue
            cell_str = str(cell).strip()
            if not cell_str:
                continue
            period = _parse_cell_as_period(cell_str)
            if period is not None:
                period_cols.append((col_idx, period))

        if period_cols:
            # Most recent period = max (year, sub-period)
            best_col, _ = max(period_cols, key=lambda x: x[1])
            return best_col

    return None


# ── Fields that must NOT have the page-level scale multiplier applied ──────────
# Earnings per share is already a per-share amount (e.g. $0.33).
# Gross margin is already a percentage (e.g. 17.2).
# Applying "× 1 000 000" to those would give nonsense values.
_NO_SCALE_FIELDS: frozenset[str] = frozenset({"earnings_per_share", "gross_margin", "operating_margin"})


# ── Value picking ─────────────────────────────────────────────────────────────

def _cell_is_yoy_pct(raw: str) -> bool:
    """
    Detect cells that are YoY-CHANGE values, NOT primary metric values.

    Only cells that are clearly *changes* are rejected:
      - Parenthetical negatives:  "(11)%" / "(11) %"
      - Signed changes:           "-18%" / "+3%"
      - Basis-points changes:     "-71 bp" / "71 bps"
      - Percentage-point changes: "-1.0 pp"

    Critically, PLAIN positive percentages like "17.2%" are NOT rejected —
    they represent valid metric values (e.g. gross margin = 17.2%).

    The previous implementation used `raw.endswith("%")` which incorrectly
    rejected every percentage including gross margin cells.
    """
    raw = raw.strip()
    # Parenthetical negative: "(11)%" or "(11) %"
    if re.match(r"^\(\d[\d,\.]*\)\s*%", raw):
        return True
    # Explicitly signed change: "-18%" or "+3%"
    if re.match(r"^[+\-]\d[\d,\.]*\s*%", raw):
        return True
    # Basis-points change: "-71 bp" / "71 bps"
    if re.search(r"\bbps?\b", raw, re.I):
        return True
    # Percentage-point change: "-1.0 pp" / "+0.5pp"
    if re.search(r"\bpp\b", raw, re.I):
        return True
    return False


def _apply_scale(norm: float, raw: str, base_scale: float, field: str) -> float:
    """
    Apply base_scale to `norm` ONLY when:
      - The raw cell string has no explicit scale suffix (B / M / billion / million / K), AND
      - The field is not in _NO_SCALE_FIELDS (per-share or percentage fields).

    Previous implementation used a blanket `abs < 1 000` guard which incorrectly
    skipped scaling for small-but-large-in-context values like 923 (= $923 million).
    That guard is removed. Field-specific exclusion is the correct mechanism.
    """
    raw_l = raw.lower().strip().replace(",", "")
    has_explicit = any(
        s in raw_l for s in ("billion", "million", "thousand", "b", "m", "k")
    )
    if has_explicit or base_scale == 1.0:
        return norm
    if field in _NO_SCALE_FIELDS:
        return norm
    return norm * base_scale


def _parse_cell_value(
    cell, base_scale: float, field: str
) -> tuple[Optional[str], Optional[float]]:
    """Parse and scale a single table cell. Returns (raw_str, scaled_float)."""
    if not cell:
        return None, None
    raw = str(cell).strip()
    if not raw or raw in {"-", "—", "n/a", "n.a.", "nm", "*", ""}:
        return None, None
    if _cell_is_yoy_pct(raw):
        return None, None
    norm = parse_number_with_scale(raw)
    if norm is None:
        return None, None
    scaled = _apply_scale(norm, raw, base_scale, field)
    return raw, scaled


# Trailing YoY-change token(s) at the end of a flattened text row.
# Examples: "-12%"  "(11)%"  "+3%"  "-71 bp"  "-71 bps"  "nm"
_TRAILING_YOY_RE = re.compile(
    r"(?:"
    r"\s+[+\-]\d+(?:\.\d+)?\s*%"       # "-18%"  "+3%"
    r"|\s+\(\d+(?:\.\d+)?\)\s*%"       # "(11)%"
    r"|\s+[+\-]?\d+(?:\.\d+)?\s*bps?"  # "-71 bp"  "71 bps"
    r"|\s+[+\-]?\d+(?:\.\d+)?\s*pp"    # "-1.0 pp" percentage points
    r"|\s+nm"                           # "nm" (not meaningful)
    r")\s*$",
    re.I,
)


def _extract_rightmost_value_from_line(
    line: str, field: str, base_scale: float
) -> tuple[Optional[str], Optional[float]]:
    """
    Extract the rightmost valid numeric value from a single text line that was
    identified as belonging to a known field alias.

    This handles lines that pdfplumber output as plain text rather than table
    cells, e.g.:
      "EPS attributable to common stockholders, diluted (GAAP) 0.40 0.62 0.60 0.12 0.33 -18%"
         → returns ("0.33", 0.33)
      "Total GAAP gross margin 18.0% 19.8% 16.3% 16.3% 17.2% -71 bp"
         → returns ("17.2", 17.2)

    Strategy:
      1. Strip the trailing YoY-change token(s) first (e.g. "-71 bp" can split
         into two whitespace tokens, "-71" then "bp", which would fool a token-
         by-token YoY check).
      2. Tokenise the remaining text on whitespace.
      3. Scan RIGHT-TO-LEFT, skipping any remaining YoY-style tokens.
      4. Return the first valid numeric token found.
    """
    # Remove the trailing YoY change indicator before tokenising.
    clean = _TRAILING_YOY_RE.sub("", line).strip()

    for tok in reversed(clean.split()):
        if _cell_is_yoy_pct(tok):
            continue
        # Strip trailing footnote markers like "(1)" that can be appended
        tok_clean = re.sub(r"\s*\(\d+\)\s*$", "", tok).strip()
        raw, norm = _parse_cell_value(tok_clean, base_scale, field)
        if norm is not None:
            return tok_clean, norm
    return None, None


def _pick_value_at_column(
    cells: list,
    target_col: Optional[int],
    base_scale: float,
    field: str,
) -> tuple[Optional[str], Optional[float]]:
    """
    Return (raw_string, scaled_float) for the target column.

    Fallback strategy when no target column is resolved:
      Scan from RIGHT TO LEFT (i.e. the most recent / rightmost data column
      first), skipping YoY-% cells.  Financial tables are normally ordered
      oldest-left → newest-right, so rightmost gives the most recent period.
    """
    # ── Primary: use the resolved most-recent-period column ──────────────
    if target_col is not None and target_col < len(cells):
        raw, norm = _parse_cell_value(cells[target_col], base_scale, field)
        if norm is not None:
            return raw, norm

    # ── Fallback: scan right-to-left, skipping YoY-% cells ───────────────
    for cell in reversed(cells[1:]):
        raw, norm = _parse_cell_value(cell, base_scale, field)
        if norm is not None:
            return raw, norm

    return None, None


# Company / quarter inference — delegated to shared meta_inference module


# ── Main extractor ────────────────────────────────────────────────────────────

def extract_from_report(pages: list[dict]) -> dict:
    """
    Table-first extraction for prepared financial reports.

    For each page:
      1. Detect scale note (in millions / in billions).
      2. For each table, identify the MOST RECENT reporting column.
      3. Scan row labels against FIELD_ALIASES; prefer GAAP rows.
      4. Pick value from the resolved column, applying scale.

    Returns {"extractions": {field: {...}}, "company_name": str, "quarter": str}.
    """
    candidates: dict[str, list[dict]] = {f: [] for f in CORE_FIELDS}

    for page in pages:
        page_num = page.get("page_num", 0)
        page_text = page.get("text", "") or ""
        tables = page.get("tables", [])
        base_scale = _detect_table_scale(page_text)

        for table in tables:
            if not table:
                continue

            target_col = _find_reporting_column(table)

            for raw_row in table:
                if not raw_row:
                    continue
                label_cell = raw_row[0]
                if not label_cell:
                    continue
                label = str(label_cell).strip()

                for field, aliases in FIELD_ALIASES.items():
                    alias_idx = _row_match_alias_idx(label, aliases)
                    if alias_idx < 0:
                        continue

                    raw_val, norm_val = _pick_value_at_column(
                        raw_row, target_col, base_scale, field
                    )
                    if raw_val is None:
                        continue

                    row_str = " | ".join(str(c or "").strip() for c in raw_row)
                    # FCF is inherently non-GAAP by definition; do not penalise.
                    is_ng = _is_non_gaap(label) and field not in _INHERENTLY_NON_GAAP_FIELDS
                    # GAAP-labelled exact alias → 1.00; generic alias → 0.95; non-GAAP → 0.85
                    confidence = (0.85 if is_ng else
                                  1.00 if alias_idx == 0 else
                                  max(0.95, 1.00 - alias_idx * 0.01))

                    candidates[field].append({
                        "raw_value":         raw_val,
                        "normalized_value":  norm_val,
                        "is_non_gaap":       is_ng,
                        "alias_priority":    -alias_idx,  # higher = more specific
                        "page_num":          page_num,
                        "confidence":        confidence,
                        "evidence_quote":    row_str[:300],
                        "evidence_ref":      f"page {page_num} table",
                        "method":            "table",
                    })

    # ── Text-line fallback for rows pdfplumber output as text, not table cells ──
    # Some PDFs (e.g. Tesla Q2 2025) have rows like:
    #   "EPS attributable to common stockholders, diluted (GAAP) 0.40 0.62 0.60 0.12 0.33 -18%"
    # pdfplumber extracts these as page TEXT rather than structured table cells,
    # so the table scanner above misses them. This pass scans page text lines
    # for any field that has no candidates yet, treating each line as a text row.
    #
    # Special case for buybacks_and_dividends: cash flow statement rows are often
    # negative (cash outflow) and formatted as parenthetical values like "(500)".
    # We accept the absolute value since the client wants the repurchase amount.
    missing_after_tables = {f for f in CORE_FIELDS if not candidates[f]}
    if missing_after_tables:
        for page in pages:
            if not missing_after_tables:
                break
            page_num = page.get("page_num", 0)
            page_text = page.get("text", "") or ""
            base_scale = _detect_table_scale(page_text)
            for line in page_text.splitlines():
                line = line.strip()
                if not line:
                    continue
                for field in list(missing_after_tables):
                    alias_idx = _row_match_alias_idx(line, FIELD_ALIASES[field])
                    if alias_idx < 0:
                        continue
                    raw_val, norm_val = _extract_rightmost_value_from_line(
                        line, field, base_scale
                    )
                    if raw_val is None:
                        continue
                    is_ng = _is_non_gaap(line) and field not in _INHERENTLY_NON_GAAP_FIELDS
                    confidence = 0.95 if not is_ng else 0.85  # text-line slightly below table
                    candidates[field].append({
                        "raw_value":      raw_val,
                        "normalized_value": norm_val,
                        "is_non_gaap":    is_ng,
                        "alias_priority": -alias_idx,
                        "page_num":       page_num,
                        "confidence":     confidence,
                        "evidence_quote": line[:300],
                        "evidence_ref":   f"page {page_num} text",
                        "method":         "text",
                    })
                    missing_after_tables.discard(field)
                    break  # one match per line is enough

    # ── Buybacks special pass: cash flow statement parenthetical values ──────
    # Repurchase rows in cash flow statements are cash outflows, so they appear
    # as parenthetical negatives: "(500)" meaning $500M paid out.
    # We take the absolute value since the client wants the repurchase amount.
    if "buybacks_and_dividends" in missing_after_tables:
        for page in pages:
            page_num = page.get("page_num", 0)
            page_text = page.get("text", "") or ""
            base_scale = _detect_table_scale(page_text)
            for line in page_text.splitlines():
                line = line.strip()
                if not line:
                    continue
                alias_idx = _row_match_alias_idx(line, FIELD_ALIASES["buybacks_and_dividends"])
                if alias_idx < 0:
                    continue
                # Try normal parse first, then strip parens for cash-outflow format
                raw_val, norm_val = _extract_rightmost_value_from_line(line, "buybacks_and_dividends", base_scale)
                if raw_val is None:
                    # Look for a parenthetical token like "(500)" at the end of the line
                    m = re.search(r"\((\d[\d,\.]*)\)\s*$", line)
                    if m:
                        raw_val = m.group(0).strip()
                        norm_val = parse_number_with_scale(m.group(1))
                        if norm_val is not None and base_scale > 1.0:
                            norm_val = abs(norm_val) * base_scale
                if raw_val is None or norm_val is None:
                    continue
                norm_val = abs(norm_val)  # always positive for the client
                candidates["buybacks_and_dividends"].append({
                    "raw_value":      raw_val,
                    "normalized_value": norm_val,
                    "is_non_gaap":    False,
                    "alias_priority": -alias_idx,
                    "page_num":       page_num,
                    "confidence":     0.95,
                    "evidence_quote": line[:300],
                    "evidence_ref":   f"page {page_num} text",
                    "method":         "text",
                })
                missing_after_tables.discard("buybacks_and_dividends")
                break

    # Select best candidate per field: GAAP first, then highest confidence.
    extractions: dict[str, dict] = {}
    for field in CORE_FIELDS:
        field_candidates = candidates[field]
        if not field_candidates:
            extractions[field] = _empty(field)
            continue

        gaap_only = [c for c in field_candidates if not c["is_non_gaap"]]
        pool = gaap_only if gaap_only else field_candidates
        # Tiebreaker order: confidence → alias specificity → earlier page
        best = max(
            pool,
            key=lambda c: (
                c["confidence"],
                c.get("alias_priority", 0),
                -c.get("page_num", 999),
            ),
        )

        extractions[field] = {
            "field_name":        field,
            "raw_value":         best["raw_value"],
            "normalized_value":  best["normalized_value"],
            "confidence":        best["confidence"],
            "evidence_quote":    best["evidence_quote"],
            "evidence_ref":      best["evidence_ref"],
            "method":            best["method"],
            "status":            "extracted",
            "alternatives": [
                {
                    "raw_value":        c["raw_value"],
                    "normalized_value": c["normalized_value"],
                    "is_non_gaap":      c["is_non_gaap"],
                }
                for c in field_candidates if c is not best
            ] or None,
        }

    return {
        "extractions":  extractions,
        "company_name": infer_company(pages),
        "quarter":      infer_quarter(pages),
    }


def _empty(field: str) -> dict:
    return {
        "field_name":        field,
        "raw_value":         None,
        "normalized_value":  None,
        "confidence":        0.0,
        "evidence_quote":    None,
        "evidence_ref":      None,
        "method":            None,
        "status":            "missing",
        "alternatives":      None,
    }
