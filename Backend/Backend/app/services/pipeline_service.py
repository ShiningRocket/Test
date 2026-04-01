"""
Extraction pipeline — 8-step workflow:

  1. Ingest      load PDF / DOCX / text into structured pages
  2. Classify    heuristic: prepared_report vs transcript
  3. Extract     table-first (reports) or regex-first (transcripts)
  4. Validate    sanity-check extracted values; flag implausible ones
  5. LLM verify  fill missing/ambiguous fields when API key is set
  6. Normalize   canonical numeric values + human-readable strings
  7. Score       rule-based investor score (Strong → Weak)
  8. Route       auto-accept high-confidence; flag low-confidence for review
"""

from __future__ import annotations

import json as _json
import logging
from pathlib import Path

from app.config import settings
from app.services.classify_service import classify_document
from app.services.sector_service import detect_sector
from app.services.normalize import format_human_readable
from app.services.pdf_service import load_document, get_full_text
from app.services.registry_service import write_document_registry_files
from app.services.scoring import compute_score
from app.services.openai_service import get_openai_client
from app.services.validate_extractions import validate_extractions
from app.extractors.prepared_report import extract_from_report
from app.extractors.transcript import extract_from_transcript
from app.extractors.llm_verify import verify_missing_fields, CORE_FIELDS
from app.extractors.llm_supplemental import extract_supplemental_fields
from app.store.document_store import get_store

logger = logging.getLogger(__name__)

# Fields whose normalized_value is a dollar amount
_DOLLAR_FIELDS = {
    "total_revenue", "gross_profit", "net_income",
    "operating_income", "operating_expenses",
    "buybacks_and_dividends", "operating_cash_flow", "free_cash_flow",
}
_PERCENT_FIELDS = {"gross_margin", "operating_margin"}

# Only flag for review when these headline fields are low-confidence
_REVIEW_TRIGGER_FIELDS = {"total_revenue", "net_income", "earnings_per_share"}
_REVIEW_CONFIDENCE_THRESHOLD = 0.75
_MIN_TEXT_CHARS = 80

# ── Extraction rules ──────────────────────────────────────────────────────────
# Declares which fields are expected for each document type.
# Fields NOT in a type's expected set are marked "not_disclosed" (shown as N/A)
# rather than "missing" (which triggers a review flag).
#
# Rationale per document type:
#   prepared_report — structured financial tables; all fields should be present.
#   transcript      — spoken narrative; cash flow items and gross_profit are
#                     rarely stated explicitly (they live in the prepared report).
_EXPECTED_FIELDS: dict[str, set[str]] = {
    "prepared_report": {
        "total_revenue", "gross_profit", "earnings_per_share",
        "net_income", "operating_income", "operating_margin",
        "gross_margin", "operating_expenses", "buybacks_and_dividends",
        "operating_cash_flow", "free_cash_flow",
    },
    "transcript": {
        "total_revenue", "earnings_per_share", "net_income",
        "operating_income", "operating_margin", "gross_margin",
        "operating_expenses", "buybacks_and_dividends",
        # gross_profit, operating_cash_flow, free_cash_flow are rarely
        # stated in a transcript — mark as N/A if not found
    },
}


def _field_unit(field: str) -> str | None:
    if field in _DOLLAR_FIELDS:
        return "USD"
    if field == "earnings_per_share":
        return "USD_per_share"
    if field in _PERCENT_FIELDS:
        return "percent"
    return None


def _build_extraction_list(
    extractions: dict[str, dict],
    supplemental: list[dict] | None = None,
) -> list[dict]:
    """
    Convert the extraction dict (plus any supplemental fields) into one ordered
    list with sequential IDs.  Supplemental fields are appended after the core
    fields — there is no separate category; they are all just fields.

    human_readable is ALWAYS derived from normalized_value + unit so that the
    display string correctly reflects the scale (e.g. 1688B not "1,688").
    raw_value is preserved as the audit trail of what was literally in the doc.
    """
    result = []
    idx = 1

    for field in CORE_FIELDS:
        ex = extractions.get(field, {})
        raw  = ex.get("raw_value")
        norm = ex.get("normalized_value")
        unit = _field_unit(field)
        # Always format from the canonical float so the unit suffix is correct.
        human = format_human_readable(norm, field, unit)
        result.append({
            "id":               idx,
            "field_name":       field,
            "raw_value":        raw,
            "normalized_value": norm,
            "human_readable":   human,
            "unit":             unit,
            "period":           ex.get("period"),
            "confidence":       float(ex.get("confidence") or 0.0),
            "evidence_quote":   ex.get("evidence_quote"),
            "evidence_ref":     ex.get("evidence_ref"),
            "method":           ex.get("method"),
            "status":           "None" if ex.get("status", "missing") == "missing" else ex.get("status"),
            "alternatives":     ex.get("alternatives"),
        })
        idx += 1

    # Append supplemental (dynamic-schema) fields as regular fields.
    for s in (supplemental or []):
        raw  = s.get("raw_value")
        norm = s.get("normalized_value")
        unit = s.get("unit")
        field_name = s.get("field_name", f"field_{idx}")
        # Format from the canonical float using the unit tag set by llm_supplemental.
        human = format_human_readable(norm, field_name, unit)
        # If formatting produced nothing (e.g. unit="other"), fall back to raw_value.
        if human is None:
            human = raw
        result.append({
            "id":               idx,
            "field_name":       field_name,
            "raw_value":        raw,
            "normalized_value": norm,
            "human_readable":   human,
            "unit":             unit,
            "period":           s.get("period"),
            "confidence":       float(s.get("confidence") or 0.0),
            "evidence_quote":   s.get("evidence_quote"),
            "evidence_ref":     s.get("evidence_ref"),
            "method":           s.get("method"),
            "status":           s.get("status", "extracted"),
            "alternatives":     None,
            # Carry the human-readable label from the LLM so the UI can display
            # a proper name (e.g. "Return on Tangible Common Equity").
            "label":            s.get("label"),
        })
        idx += 1

    return result


def _overall_confidence(
    extractions: dict[str, dict],
    supplemental: list[dict] | None = None,
) -> float:
    """
    Average confidence across all extracted fields.

    Excludes:
      - not_disclosed fields (document type is not expected to contain them)
      - missing / None fields (not found; their 0.0 would unfairly drag the score)

    Includes:
      - All core fields with status "extracted" or "ambiguous"
      - All supplemental/dynamic fields (they are always "extracted" if present)
    """
    applicable: list[float] = [
        float(ex.get("confidence") or 0.0)
        for ex in extractions.values()
        if ex.get("status") not in {"not_disclosed", "missing", "None"}
    ]
    for s in (supplemental or []):
        applicable.append(float(s.get("confidence") or 0.0))

    return round(sum(applicable) / len(applicable), 3) if applicable else 0.0


def _derive_operating_margin(extractions: dict[str, dict]) -> dict[str, dict]:
    """
    Calculate operating_margin from operating_income / total_revenue when the
    document doesn't explicitly state it but both source fields are extracted.
    """
    if extractions.get("operating_margin", {}).get("status") == "extracted":
        return extractions

    oi_ex  = extractions.get("operating_income", {})
    rev_ex = extractions.get("total_revenue", {})
    oi     = oi_ex.get("normalized_value") if oi_ex.get("status") == "extracted" else None
    rev    = rev_ex.get("normalized_value") if rev_ex.get("status") == "extracted" else None

    if oi is None or rev is None or rev == 0:
        return extractions

    margin = round((oi / rev) * 100, 4)
    if not (0 <= margin <= 100):
        return extractions

    conf = round(min(
        float(oi_ex.get("confidence") or 0.0),
        float(rev_ex.get("confidence") or 0.0),
    ) * 0.90, 3)  # slight discount for derivation vs explicit statement

    # Format at full precision: strip trailing zeros (e.g. 17.2000 → "17.2%")
    margin_str = f"{margin:.4f}".rstrip("0").rstrip(".") + "%"

    result = dict(extractions)
    result["operating_margin"] = {
        "field_name":       "operating_margin",
        "raw_value":        margin_str,
        "normalized_value": margin,
        "confidence":       conf,
        "evidence_quote":   (
            f"Derived: operating_income ({oi_ex.get('raw_value')}) ÷ "
            f"total_revenue ({rev_ex.get('raw_value')}) = {margin_str}"
        ),
        "evidence_ref":     "derived",
        "method":           "derived",
        "status":           "extracted",
        "alternatives":     None,
    }
    logger.info("Derived operating_margin=%s from OI=%s / Rev=%s",
                margin_str, oi_ex.get("raw_value"), rev_ex.get("raw_value"))
    return result


def _extract_metadata_with_llm(
    client,
    pages: list[dict],
    model: str,
    company: str | None,
    quarter: str | None,
) -> tuple[str | None, str | None]:
    """Lightweight LLM call to fill in company_name / quarter when deterministic inference fails."""
    if company and quarter:
        return company, quarter

    text_sample = "\n\n".join(
        p.get("text", "") for p in pages[:4] if p.get("text")
    )[:4_000]

    fields_needed = []
    if not company:
        fields_needed.append('"company_name": "The full company name (e.g. Tesla, Inc.)"')
    if not quarter:
        fields_needed.append('"quarter": "The reporting period (e.g. Q2 2025)"')

    prompt = (
        "Extract the following from this earnings document.\n"
        "Return ONLY a JSON object:\n{\n  "
        + ",\n  ".join(fields_needed)
        + "\n}\nIf a value cannot be determined, use null.\n\n"
        f"DOCUMENT TEXT (first section):\n{text_sample}"
    )

    try:
        resp = client.chat.completions.create(
            model=model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": "You are a document metadata extractor. Return only the requested JSON object."},
                {"role": "user",   "content": prompt},
            ],
        )
        data = _json.loads(resp.choices[0].message.content)
        return data.get("company_name") or company, data.get("quarter") or quarter
    except Exception:
        logger.warning("LLM metadata extraction failed; using deterministic results")
        return company, quarter


def process_document(document_id: int) -> None:
    """
    Full extraction pipeline for one uploaded document.
    Runs in a background thread via FastAPI BackgroundTasks.
    """
    store = get_store()
    doc = store.get_internal(document_id)
    if not doc:
        return

    model_name = (settings.openai_model or "gpt-4o-mini").strip()

    try:
        # Step 1: Ingest
        store.update(document_id, status="ingesting", step="ingesting", progress=15)

        file_path = Path(settings.upload_dir) / str(document_id) / doc["filename"]
        loaded    = load_document(file_path)
        pages     = loaded["pages"]
        full_text = get_full_text(loaded)

        if len(full_text.strip()) < _MIN_TEXT_CHARS:
            raise ValueError(
                f"Only {len(full_text.strip())} characters extracted. "
                "The file may be a scanned PDF without selectable text."
            )

        store.update(
            document_id,
            source_text_chars=len(full_text),
            llm_transcript_char_limit=int(settings.openai_chunk_chars),
            llm_transcript_chars_sent=min(len(full_text), int(settings.openai_chunk_chars)),
            transcript_truncated_for_model=len(full_text) > int(settings.openai_chunk_chars),
        )

        # Step 2: Classify
        store.update(document_id, step="classifying", progress=25)
        doc_type = classify_document(pages)
        sector   = detect_sector(pages)
        store.update(document_id, doc_type=doc_type, sector=sector)
        logger.info("Document %d classified as: %s  sector: %s", document_id, doc_type, sector)

        # Step 3: Extract
        store.update(document_id, status="extracting", step="extracting", progress=45)

        company: str | None = doc.get("company_name") or doc.get("company")
        quarter: str | None = doc.get("quarter") or doc.get("fiscal_period")

        if doc_type == "prepared_report":
            result = extract_from_report(pages)
            extraction_method = "table"
        else:
            result = extract_from_transcript(pages)
            extraction_method = "regex"

        extractions: dict[str, dict] = result["extractions"]
        company = company or result.get("company_name")
        quarter = quarter or result.get("quarter")

        # Step 4: Sanity validation
        extractions = validate_extractions(extractions)

        # Step 5: LLM verification (fills missing/ambiguous fields when key is set)
        store.update(document_id, step="verifying", progress=65)
        client = get_openai_client()

        supplemental: list[dict] = []

        if client is not None:
            extractions = verify_missing_fields(client, pages, extractions, model=model_name)
            if any(ex.get("method") == "llm_verify" for ex in extractions.values()):
                extraction_method = f"{extraction_method}+llm_verify"

            company, quarter = _extract_metadata_with_llm(client, pages, model_name, company, quarter)

            # Step 5.5: Supplemental LLM pass — company-type-specific fields
            supplemental = extract_supplemental_fields(
                client, pages, sector, extractions, model=model_name
            )
            if supplemental:
                extraction_method = f"{extraction_method}+llm_supplemental"
                logger.info(
                    "Document %d: %d supplemental field(s) extracted",
                    document_id, len(supplemental),
                )

        # Step 6: Derive operating_margin if not found directly
        extractions = _derive_operating_margin(extractions)

        # Apply extraction rules: fields not expected for this document type
        # are marked "not_disclosed" (displayed as N/A) rather than "missing"
        # (which would trigger a review flag and drag down accuracy scoring).
        expected = _EXPECTED_FIELDS.get(doc_type, set(CORE_FIELDS))
        for field, ex in extractions.items():
            if ex.get("status") == "missing" and field not in expected:
                extractions[field] = {**ex, "status": "not_disclosed"}

        # Propagate period to every field that doesn't have one
        if quarter:
            for ex in extractions.values():
                if not ex.get("period"):
                    ex["period"] = quarter

        # Step 7: Score
        store.update(document_id, step="scoring", progress=80)
        # Merge supplemental into the single extraction list — no separate category.
        extraction_list = _build_extraction_list(extractions, supplemental)
        overall_conf    = _overall_confidence(extractions, supplemental)
        score, score_numeric, rationale = compute_score(
            full_text, extraction_list, supplemental, sector
        )

        # Step 8: Review routing
        needs_review = any(
            ex.get("status") in {"None", "ambiguous"}
            or float(ex.get("confidence") or 0.0) < _REVIEW_CONFIDENCE_THRESHOLD
            for ex in extraction_list
            if ex.get("field_name") in _REVIEW_TRIGGER_FIELDS
        )
        final_status = "needs_review" if needs_review else "completed"

        store.update(
            document_id,
            company_name=company,
            quarter=quarter,
            score=score,
            score_numeric=score_numeric,
            score_rationale=rationale,
            overall_confidence=overall_conf,
        )
        # Pass empty list as extended — all fields now live in extractions.
        store.set_extractions(document_id, extraction_list, [])
        store.update(
            document_id,
            status=final_status,
            step="completed",
            progress=100,
            error=None,
            extraction_method=extraction_method,
            openai_model_used=model_name if "llm" in extraction_method else None,
        )

        finalized = store.get_internal(document_id)
        if finalized:
            write_document_registry_files(finalized)

    except Exception as exc:
        logger.exception("Pipeline failed for document %d", document_id)
        store.update(
            document_id,
            status="failed",
            step="failed",
            progress=100,
            error=str(exc),
            extraction_method=None,
            openai_model_used=None,
        )
