import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.config import settings
from app.schemas.documents import DocumentListItem, DocumentOut
from app.schemas.review import ReviewRequest
from app.schemas.upload import UploadResponse
from app.services.pipeline_service import process_document
from app.services.registry_service import write_document_registry_files
from app.store.document_store import get_store

app = FastAPI(title="Earnings Extractor API", version="1.0.0")
ALLOWED_EXTENSIONS = {".pdf", ".txt", ".md", ".docx"}

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class EvaluationFieldInput(BaseModel):
    field_name: str
    expected_value: float


class EvaluationRequest(BaseModel):
    fields: list[EvaluationFieldInput]
    tolerance_ratio: float = 0.01


@app.on_event("startup")
def on_startup() -> None:
    Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
    Path(settings.registry_dir).mkdir(parents=True, exist_ok=True)
    Path(settings.registry_dir).joinpath("exports").mkdir(parents=True, exist_ok=True)


@app.get("/health")
def health() -> dict[str, Any]:
    key_set = bool((settings.openai_api_key or "").strip())
    return {
        "status": "ok",
        "openai_configured": key_set,
        "openai_model": settings.openai_model,
        "openai_chunk_chars": settings.openai_chunk_chars,
        "storage": "memory",
        "version": "1.0.0",
    }


@app.post("/documents", response_model=UploadResponse)
def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    company: str | None = Form(default=None),
    fiscal_period: str | None = Form(default=None),
) -> UploadResponse:
    safe_filename = Path(file.filename).name
    extension = Path(safe_filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    store = get_store()
    file_bytes = file.file.read()
    document_id = store.create(
        filename=safe_filename,
        company=company,
        fiscal_period=fiscal_period,
        file_bytes=file_bytes,
    )

    background_tasks.add_task(process_document, document_id)
    return UploadResponse(document_id=document_id, status="queued")


@app.get("/documents", response_model=list[DocumentListItem])
def list_documents() -> list[DocumentListItem]:
    store = get_store()
    return [DocumentListItem.model_validate(d) for d in store.list_newest_first()]


@app.get("/documents/{document_id}", response_model=DocumentOut)
def get_document(document_id: int) -> DocumentOut:
    store = get_store()
    doc = store.get(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    return _doc_to_out(doc)


@app.post("/documents/{document_id}/review", response_model=DocumentOut)
def review_document(document_id: int, request: ReviewRequest) -> DocumentOut:
    store = get_store()
    if store.get(document_id) is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    store.apply_review(document_id, [f.model_dump() for f in request.fields])
    doc = store.get(document_id)
    assert doc is not None
    write_document_registry_files(doc)
    return _doc_to_out(doc)


@app.get("/documents/{document_id}/export")
def export_document(document_id: int, format: str = "xlsx") -> FileResponse:
    store = get_store()
    doc = store.get(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    csv_path, xlsx_path, evidence_path, review_path = write_document_registry_files(doc)

    format_map = {
        "xlsx":   (xlsx_path,     "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        "csv":    (csv_path,      "text/csv"),
        "json":   (evidence_path, "application/json"),
        "review": (review_path,   "text/csv"),
    }
    if format not in format_map:
        raise HTTPException(status_code=400, detail="Unsupported format. Use xlsx, csv, json, or review.")

    file_path, media_type = format_map[format]
    if not file_path.exists():
        raise HTTPException(
            status_code=500,
            detail=f"Export file could not be generated ({format}). Check backend logs.",
        )
    return FileResponse(path=str(file_path), media_type=media_type, filename=file_path.name)


@app.post("/documents/{document_id}/evaluate")
def evaluate_document(document_id: int, request: EvaluationRequest) -> dict:
    store = get_store()
    doc = store.get(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    predictions = {ex["field_name"]: ex.get("normalized_value") for ex in doc["extractions"]}
    total = len(request.fields)
    if total == 0:
        raise HTTPException(status_code=400, detail="At least one expected field is required.")

    correct = 0
    details: list[dict] = []
    tolerance = max(0.0, request.tolerance_ratio)

    for item in request.fields:
        predicted = predictions.get(item.field_name)
        expected = item.expected_value
        is_correct, error_ratio = _check_prediction(predicted, expected, tolerance)
        if is_correct:
            correct += 1
        details.append({
            "field_name": item.field_name,
            "predicted": predicted,
            "expected": expected,
            "is_correct": is_correct,
            "error_ratio": error_ratio,
        })

    accuracy = correct / total
    return {
        "document_id": document_id,
        "accuracy": accuracy,
        "total_fields": total,
        "correct_fields": correct,
        "meets_90_percent_target": accuracy >= 0.9,
        "details": details,
    }


def _check_prediction(
    predicted: float | None,
    expected: float,
    tolerance_ratio: float,
) -> tuple[bool, float | None]:
    """
    Relative error for large magnitudes; absolute band for small values (e.g. EPS).
    """
    if predicted is None:
        return False, None
    pred = float(predicted)
    diff = abs(pred - expected)
    ae = abs(expected)
    if ae < 1e-12:
        return diff <= max(tolerance_ratio, 1e-9), diff
    err_ratio = diff / ae
    if ae < 100:
        return diff <= max(0.02, ae * max(tolerance_ratio, 0.05)), err_ratio
    return err_ratio <= tolerance_ratio, err_ratio


def _doc_to_out(doc: dict) -> DocumentOut:
    return DocumentOut.model_validate({
        "id": doc["id"],
        "filename": doc.get("filename"),
        "company_name": doc.get("company_name"),
        "quarter": doc.get("quarter"),
        "doc_type": doc.get("doc_type"),
        "sector": doc.get("sector"),
        "score": doc.get("score"),
        "score_numeric": doc.get("score_numeric"),
        "score_rationale": doc.get("score_rationale"),
        "overall_confidence": doc.get("overall_confidence"),
        "status": doc["status"],
        "step": doc["step"],
        "progress": doc["progress"],
        "error": doc.get("error"),
        "created_at": doc["created_at"],
        "updated_at": doc["updated_at"],
        "extractions": doc.get("extractions", []),
        "extraction_method": doc.get("extraction_method"),
        "openai_model_used": doc.get("openai_model_used"),
        "source_text_chars": doc.get("source_text_chars"),
        "transcript_truncated_for_model": doc.get("transcript_truncated_for_model"),
    })
