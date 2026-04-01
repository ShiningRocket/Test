"""
Heuristic document classifier.

Returns "prepared_report" or "transcript" based on keyword signals in
extracted page text. No LLM is used here; this is deterministic.

Design principle: use deterministic classification first.
"""

from __future__ import annotations

REPORT_HINTS = [
    "condensed consolidated",
    "financial summary",
    "total revenues",
    "total revenue",
    "income from operations",
    "operating expenses",
    "gross margin",
    "stockholders",
    "earnings per share",
    "gaap gross margin",
    "non-gaap",
    "balance sheet",
    "cash and cash equivalents",
    "quarterly results",
    "selected financial data",
]

TRANSCRIPT_HINTS = [
    "operator:",
    "operator",
    "earnings call",
    "conference call",
    "good morning",
    "good afternoon",
    "good evening",
    "thank you for joining",
    "question-and-answer",
    "question and answer",
    "moderator",
    "we have the following",
    "analyst",
    "joining us today",
    "please go ahead",
    "next question",
]


def classify_document(pages: list[dict]) -> str:
    """
    Classify document type based on heuristic keyword scoring.

    Args:
        pages: list of page dicts with at least a "text" key.

    Returns:
        "prepared_report" or "transcript"
    """
    full_text = "\n".join(p.get("text", "").lower() for p in pages)

    report_score = sum(1 for h in REPORT_HINTS if h in full_text)
    transcript_score = sum(1 for h in TRANSCRIPT_HINTS if h in full_text)

    return "prepared_report" if report_score >= transcript_score else "transcript"
