"""Centralized value normalization for extracted financial metrics."""

from __future__ import annotations

import re


def parse_number_with_scale(raw: str | None) -> float | None:
    """
    Convert a human-readable financial string to a canonical float.

    Handles:
      - Scale suffixes: billion/B, million/M, thousand/K
      - Currency symbols: $
      - Parenthetical negatives: (1,234)
      - Percentages: "17.2%" → 17.2
      - Commas in numbers
    """
    if not raw:
        return None

    original = raw.strip()

    # Percentage: strip % and return the numeric value
    if "%" in original:
        cleaned = re.sub(r"[%$,\s]", "", original.replace("(", "").replace(")", ""))
        try:
            val = float(cleaned)
            return -val if original.strip().startswith("(") else val
        except ValueError:
            return None

    value = original.lower().strip()
    negative = False

    # Parenthetical negatives: (1,234) or (1.2B)
    if re.match(r"^\([\d,\.\s]+\)\s*(?:billion|million|thousand|[bmk])?$", value):
        negative = True
        value = re.sub(r"[()]", "", value).strip()
    elif re.match(r"^\(.*\)$", value):
        negative = True
        value = value[1:-1].strip()

    if value.startswith("-"):
        negative = True
        value = value[1:]

    value = value.replace("$", "").replace(",", "").strip()

    multiplier = 1.0
    if "trillion" in value:
        multiplier = 1_000_000_000_000.0
        value = value.replace("trillion", "").strip()
    elif value.endswith("t") and not value[:-1].isalpha():
        multiplier = 1_000_000_000_000.0
        value = value[:-1].strip()
    elif "billion" in value:
        multiplier = 1_000_000_000.0
        value = value.replace("billion", "").strip()
    elif value.endswith("b") and not value[:-1].isalpha():
        multiplier = 1_000_000_000.0
        value = value[:-1].strip()
    elif "million" in value:
        multiplier = 1_000_000.0
        value = value.replace("million", "").strip()
    elif value.endswith("m") and not value[:-1].isalpha():
        multiplier = 1_000_000.0
        value = value[:-1].strip()
    elif "thousand" in value:
        multiplier = 1_000.0
        value = value.replace("thousand", "").strip()
    elif value.endswith("k") and not value[:-1].isalpha():
        multiplier = 1_000.0
        value = value[:-1].strip()

    try:
        parsed = float(value) * multiplier
    except ValueError:
        return None

    return -parsed if negative else parsed


# ── Unit constants ─────────────────────────────────────────────────────────────

# Core fields whose unit is known statically.
_PERCENT_FIELDS   = {"gross_margin", "operating_margin"}
_PER_SHARE_FIELDS = {"earnings_per_share"}

# Unit tag values used by dynamic/supplemental fields.
_UNIT_USD       = "USD"
_UNIT_PERCENT   = "percent"
_UNIT_PER_SHARE = "USD_per_share"
_UNIT_COUNT     = "count"


def _format_dollar(value: float) -> str:
    """
    Format a dollar amount at full precision.

    Rules:
      - Preserve every significant digit — never round to fewer digits than
        the source number contains.
      - Use B/M/K suffix to keep the number readable.
      - Strip trailing zeros after the decimal point.
      - Add thousands separators to the integer part when >= 1,000 units.

    Examples:
      1_688_000_000_000  →  "$1,688B"
      22_496_000_000     →  "$22.496B"
      4_100_000_000      →  "$4.1B"
      16_661_000         →  "$16.661M"
      923_000_000        →  "$923M"
      500_000            →  "$500K"
      1_234              →  "$1,234"
      0.33               →  "$0.33"
    """
    abs_val = abs(value)
    sign    = "-" if value < 0 else ""

    def _fmt(scaled: float, suffix: str) -> str:
        # Split into integer and fractional parts.
        int_part = int(scaled)
        frac     = scaled - int_part
        # Format fractional part at up to 6 decimal places, strip trailing zeros.
        if frac > 1e-9:
            frac_str = f"{frac:.6f}"[1:].rstrip("0")  # ".661000" → ".661"
        else:
            frac_str = ""
        # Add thousands separator to integer part.
        int_str = f"{int_part:,}"
        return f"{sign}${int_str}{frac_str}{suffix}"

    if abs_val >= 1_000_000_000_000:
        return _fmt(abs_val / 1_000_000_000_000, "T")

    if abs_val >= 1_000_000_000:
        return _fmt(abs_val / 1_000_000_000, "B")

    if abs_val >= 1_000_000:
        return _fmt(abs_val / 1_000_000, "M")

    if abs_val >= 1_000:
        return _fmt(abs_val / 1_000, "K")

    # Sub-thousand dollar amounts (e.g. EPS fallback, small fees)
    raw = f"{abs_val:.6f}".rstrip("0").rstrip(".")
    return f"{sign}${raw}"


def format_human_readable(
    value: float | None,
    field: str,
    unit: str | None = None,
) -> str | None:
    """
    Format a normalised float as a clean, human-readable display string.

    The `unit` parameter (from dynamic/supplemental fields) takes priority
    over the static field-name lookup.  This ensures that a supplemental
    field tagged "percent" is always shown as "9.4%" regardless of its name.

    Unit tags accepted:
      "USD"          → dollar amount with B/M/K suffix
      "percent"      → "9.4%"
      "USD_per_share"→ "$1.96"
      "count"        → plain integer with commas
      "other"        → return as-is (caller should use raw_value instead)

    Static field-name fallbacks (for core fields that have no unit tag):
      gross_margin / operating_margin → percent
      earnings_per_share              → USD_per_share
      everything else                 → USD
    """
    if value is None:
        return None

    # Resolve effective unit
    effective_unit: str
    if unit and unit not in ("other", ""):
        effective_unit = unit
    elif field in _PERCENT_FIELDS:
        effective_unit = _UNIT_PERCENT
    elif field in _PER_SHARE_FIELDS:
        effective_unit = _UNIT_PER_SHARE
    else:
        effective_unit = _UNIT_USD

    if effective_unit == _UNIT_PERCENT:
        # Preserve up to 4 decimal places, strip trailing zeros.
        raw = f"{value:.4f}".rstrip("0").rstrip(".")
        return f"{raw}%"

    if effective_unit == _UNIT_PER_SHARE:
        # Per-share values: keep 2 decimal places (standard for EPS display).
        return f"${value:.2f}"

    if effective_unit == _UNIT_COUNT:
        return f"{int(round(value)):,}"

    # Default: dollar amount
    return _format_dollar(value)


def normalize_field(
    field: str,
    raw_value: str | None,
    llm_normalized: float | None = None,
    unit: str | None = None,
) -> tuple[float | None, str | None]:
    """
    Parse raw_value; fall back to llm_normalized if parsing fails.
    Returns (normalized_float, human_readable_str).
    """
    norm: float | None = None

    if isinstance(raw_value, str):
        norm = parse_number_with_scale(raw_value)

    if norm is None and isinstance(llm_normalized, (int, float)):
        norm = float(llm_normalized)

    return norm, format_human_readable(norm, field, unit)
