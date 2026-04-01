"""
In-memory document store with disk persistence.

Each uploaded file is a Document. One document_id is assigned per upload and
serves as the sole identifier throughout the pipeline.  No separate "job" concept
exists; the document itself tracks its own processing status and results.

Persistence: every mutation is flushed to {registry_dir}/document_store.json so
the store survives hot-reloads and backend restarts without losing documents.
"""

from __future__ import annotations

import copy
import json
import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config import settings

logger = logging.getLogger(__name__)

_DATETIME_FORMAT = "%Y-%m-%dT%H:%M:%S.%f"


def _to_json_safe(obj: Any) -> Any:
    """Recursively convert objects to JSON-serialisable types."""
    if isinstance(obj, datetime):
        return obj.strftime(_DATETIME_FORMAT)
    if isinstance(obj, dict):
        return {k: _to_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_json_safe(v) for v in obj]
    return obj


def _from_json_safe(obj: Any) -> Any:
    """Reverse: turn ISO-string datetime fields back into datetime objects."""
    if isinstance(obj, dict):
        result: dict[str, Any] = {}
        for k, v in obj.items():
            if k in ("created_at", "updated_at") and isinstance(v, str):
                try:
                    result[k] = datetime.strptime(v, _DATETIME_FORMAT)
                except ValueError:
                    result[k] = v
            else:
                result[k] = _from_json_safe(v)
        return result
    if isinstance(obj, list):
        return [_from_json_safe(v) for v in obj]
    return obj


class DocumentStore:
    """Thread-safe in-memory document store with JSON-file persistence."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._docs: dict[int, dict[str, Any]] = {}
        self._next_id = 1
        self._store_path = Path(settings.registry_dir) / "document_store.json"
        self._load()

    # ── Persistence ──────────────────────────────────────────────────────────

    def _load(self) -> None:
        """Load persisted documents from disk (called once on startup)."""
        try:
            if not self._store_path.exists():
                return
            raw = json.loads(self._store_path.read_text(encoding="utf-8"))
            docs_raw: dict[str, Any] = raw.get("docs", {})
            for id_str, doc_raw in docs_raw.items():
                doc = _from_json_safe(doc_raw)
                doc_id = int(id_str)
                self._docs[doc_id] = doc
            self._next_id = max(self._docs.keys(), default=0) + 1
            logger.info(
                "DocumentStore: loaded %d document(s) from disk (next_id=%d)",
                len(self._docs),
                self._next_id,
            )
        except Exception:
            logger.exception("DocumentStore: failed to load from disk — starting fresh")
            self._docs = {}
            self._next_id = 1

    def _save(self) -> None:
        """Flush current state to disk. Must be called while the lock is held."""
        try:
            self._store_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "docs": {str(k): _to_json_safe(v) for k, v in self._docs.items()},
            }
            tmp = self._store_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._store_path)
        except Exception:
            logger.exception("DocumentStore: failed to persist state to disk")

    # ── Public API ───────────────────────────────────────────────────────────

    def create(
        self,
        *,
        filename: str,
        company: str | None,
        fiscal_period: str | None,
        file_bytes: bytes,
    ) -> int:
        """Persist file to disk and create an in-memory document record. Returns document_id."""
        with self._lock:
            document_id = self._next_id
            self._next_id += 1
            now = datetime.utcnow()

            doc_dir = Path(settings.upload_dir) / str(document_id)
            doc_dir.mkdir(parents=True, exist_ok=True)
            (doc_dir / filename).write_bytes(file_bytes)

            self._docs[document_id] = {
                # Identity
                "id": document_id,
                "filename": filename,

                # User-supplied hints (may be None — pipeline auto-extracts)
                "company": company,
                "fiscal_period": fiscal_period,

                # Pipeline-extracted metadata
                "company_name": company,
                "quarter": fiscal_period,
                "doc_type": None,           # "prepared_report" | "transcript"
                "sector": None,             # "financial" | "technology" | "energy" | "general"

                # Investor score
                "score": None,              # Strong | Positive | Neutral | Negative | Weak
                "score_numeric": None,      # 0–100 numeric equivalent
                "score_rationale": None,
                "overall_confidence": None,

                # Pipeline lifecycle
                "status": "queued",         # queued → ingesting → classifying →
                                            # extracting → verifying → scoring →
                                            # completed | needs_review | failed
                "step": "queued",
                "progress": 0,
                "error": None,
                "created_at": now,
                "updated_at": now,

                # Extraction results
                "extractions": [],          # list of field-level ExtractionOut dicts
                "extended_extractions": [],

                # Diagnostics
                "extraction_method": None,  # "table" | "regex" | "table+llm_verify" etc.
                "openai_model_used": None,
                "source_text_chars": None,
                "llm_transcript_char_limit": None,
                "llm_transcript_chars_sent": None,
                "transcript_truncated_for_model": None,
            }
            self._save()
            return document_id

    def get(self, document_id: int) -> dict[str, Any] | None:
        with self._lock:
            doc = self._docs.get(document_id)
            return copy.deepcopy(doc) if doc else None

    def get_internal(self, document_id: int) -> dict[str, Any] | None:
        """Return live reference (no copy). Use only inside the pipeline worker."""
        with self._lock:
            return self._docs.get(document_id)

    def list_newest_first(self) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._docs.values())
        items.sort(key=lambda d: d["created_at"], reverse=True)
        return [self._summary(d) for d in items]

    def update(self, document_id: int, **fields: Any) -> None:
        with self._lock:
            doc = self._docs.get(document_id)
            if not doc:
                return
            for key, value in fields.items():
                doc[key] = value
            doc["updated_at"] = datetime.utcnow()
            self._save()

    def set_extractions(
        self,
        document_id: int,
        extractions: list[dict[str, Any]],
        extended: list[dict[str, Any]],
    ) -> None:
        with self._lock:
            doc = self._docs.get(document_id)
            if not doc:
                return
            doc["extractions"] = extractions
            doc["extended_extractions"] = extended
            doc["updated_at"] = datetime.utcnow()
            self._save()

    def apply_review(self, document_id: int, fields: list[dict[str, Any]]) -> None:
        with self._lock:
            doc = self._docs.get(document_id)
            if not doc:
                return
            by_name = {ex["field_name"]: ex for ex in doc["extractions"]}
            for f in fields:
                name = f.get("field_name")
                if not name or name not in by_name:
                    continue
                ex = by_name[name]
                for key in ("normalized_value", "raw_value", "human_readable",
                            "unit", "period", "status"):
                    if key in f:
                        ex[key] = f[key]
                try:
                    prev_conf = float(ex.get("confidence", 0))
                except (TypeError, ValueError):
                    prev_conf = 0.0
                ex["confidence"] = max(prev_conf, 0.9)
                ex["method"] = "reviewed"
            doc["status"] = "completed"
            doc["step"] = "reviewed"
            doc["progress"] = 100
            doc["updated_at"] = datetime.utcnow()
            self._save()

    @staticmethod
    def _summary(doc: dict[str, Any]) -> dict[str, Any]:
        """Lightweight snapshot for list endpoints."""
        return {
            "id": doc["id"],
            "filename": doc.get("filename"),
            "company_name": doc.get("company_name"),
            "quarter": doc.get("quarter"),
            "doc_type": doc.get("doc_type"),
            "score": doc.get("score"),
            "score_numeric": doc.get("score_numeric"),
            "overall_confidence": doc.get("overall_confidence"),
            "status": doc["status"],
            "step": doc["step"],
            "progress": doc["progress"],
            "created_at": doc["created_at"],
            "updated_at": doc["updated_at"],
            "extraction_method": doc.get("extraction_method"),
        }


_store: DocumentStore | None = None


def get_store() -> DocumentStore:
    global _store
    if _store is None:
        _store = DocumentStore()
    return _store
