"""Pydantic output schemas for the earnings document API."""

from datetime import datetime
from pydantic import BaseModel, ConfigDict


class ExtractionOut(BaseModel):
    """One extracted financial field with evidence and confidence."""

    model_config = ConfigDict(extra="ignore")

    id: int
    field_name: str
    label: str | None = None          # human-readable name for dynamic fields
    raw_value: str | None
    normalized_value: float | None
    human_readable: str | None = None
    unit: str | None
    period: str | None
    confidence: float
    evidence_quote: str | None
    evidence_ref: str | None
    method: str | None = None
    status: str
    alternatives: dict | list | None = None


class DocumentOut(BaseModel):
    """Full document detail including all extraction results."""

    model_config = ConfigDict(extra="ignore")

    id: int
    filename: str | None = None
    company_name: str | None = None
    quarter: str | None = None
    doc_type: str | None = None          # "prepared_report" | "transcript"
    sector: str | None = None            # "financial" | "technology" | "energy" | "general"
    score: str | None = None             # Strong | Positive | Neutral | Negative | Weak
    score_numeric: int | None = None     # 0–100 numeric equivalent
    score_rationale: str | None = None
    overall_confidence: float | None = None
    status: str
    step: str
    progress: int
    error: str | None = None
    created_at: datetime
    updated_at: datetime
    extractions: list[ExtractionOut]
    extraction_method: str | None = None
    openai_model_used: str | None = None
    source_text_chars: int | None = None
    transcript_truncated_for_model: bool | None = None


class DocumentListItem(BaseModel):
    """Summary row for the documents list endpoint."""

    model_config = ConfigDict(extra="ignore")

    id: int
    filename: str | None = None
    company_name: str | None = None
    quarter: str | None = None
    doc_type: str | None = None
    score: str | None = None
    score_numeric: int | None = None
    overall_confidence: float | None = None
    status: str
    step: str
    progress: int
    created_at: datetime
    updated_at: datetime
    extraction_method: str | None = None
