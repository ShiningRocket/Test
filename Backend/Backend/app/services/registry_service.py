"""
Write extraction results to the on-disk registry.

Four files are produced per document:
  metrics.csv        — one flat row with only the fields actually extracted
  metrics.xlsx       — formatted workbook with only extracted fields
  evidence.json      — full extraction detail with evidence quotes
  review_flags.csv   — fields that need human review

Dynamic schema: the output contains only fields that were actually found in
the document. Fields that were not found are omitted entirely — no empty rows,
no "Not found" placeholders. The column set therefore varies per document.

All extracted fields — whether from the deterministic extractor, the LLM
verification pass, or the LLM supplemental pass — are treated identically.
There is no "supplemental" category in any output file.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import logging

from app.config import settings

logger = logging.getLogger(__name__)

# Fallback human-readable labels for known field names.
# Any field not in this map gets a title-cased version of its snake_case name.
_KNOWN_LABELS: dict[str, str] = {
    "total_revenue":                    "Total Revenue",
    "gross_profit":                     "Gross Profit",
    "earnings_per_share":               "EPS (Diluted, GAAP)",
    "net_income":                       "Net Income",
    "operating_income":                 "Operating Income",
    "operating_margin":                 "Operating Margin",
    "gross_margin":                     "Gross Margin",
    "operating_expenses":               "Operating Expenses",
    "buybacks_and_dividends":           "Buybacks and Dividends",
    "operating_cash_flow":              "Operating Cash Flow",
    "free_cash_flow":                   "Free Cash Flow",
}

# XLSX colour palette
_DARK_BLUE  = "1F3864"
_STEEL_BLUE = "4472C4"
_LIGHT_BLUE = "D9E1F2"
_WHITE      = "FFFFFF"
_GREY_BG    = "F5F5F5"
_AMBER      = "FFF2CC"
_GREEN_BG   = "E2EFDA"
_GREEN_DARK = "375623"
_RED_BG     = "FFE6E6"
_RED_DARK   = "9C0006"
_GREY_DARK  = "808080"

_SCORE_COLORS = {
    "Strong":   ("C6EFCE", "375623"),
    "Positive": ("DDEBF7", "1F3864"),
    "Neutral":  ("FFF2CC", "7F6000"),
    "Negative": ("FFDDC1", "833C00"),
    "Weak":     ("FFE6E6", "9C0006"),
}


def _exports_path() -> Path:
    path = Path(settings.registry_dir) / "exports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _field_label(ex: dict) -> str:
    """Return a human-readable label for an extraction dict."""
    # Prefer an explicit label (set by the LLM supplemental pass).
    if ex.get("label"):
        return ex["label"]
    field_name = ex.get("field_name", "")
    return _KNOWN_LABELS.get(field_name, field_name.replace("_", " ").title())


def _extracted_fields(doc: dict[str, Any]) -> list[dict]:
    """
    Return only the extractions that have an actual value — status == "extracted".
    Fields with status "missing", "None", "not_disclosed", or "ambiguous" are excluded.
    All fields are treated uniformly regardless of their origin.
    """
    return [
        ex for ex in doc.get("extractions", [])
        if ex.get("status") == "extracted"
    ]


def _build_csv_row(doc: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """
    Build a CSV row containing only extracted fields.
    Returns (row_dict, fieldnames_list) so the caller can write the correct header.
    """
    overall_confidence = doc.get("overall_confidence")
    if overall_confidence is None:
        confs = [float(ex.get("confidence") or 0.0) for ex in doc.get("extractions", [])]
        overall_confidence = round(sum(confs) / len(confs), 3) if confs else 0.0

    fields = _extracted_fields(doc)

    row: dict[str, Any] = {
        "company_name": doc.get("company_name") or "",
        "quarter":      doc.get("quarter") or "",
        "doc_type":     doc.get("doc_type") or "",
    }

    for ex in fields:
        fname = ex.get("field_name", "")
        if not fname:
            continue
        val = ex.get("human_readable") or ex.get("raw_value") or ""
        row[fname] = val

    row["score"]              = doc.get("score") or ""
    row["score_rationale"]    = doc.get("score_rationale") or ""
    row["overall_confidence"] = f"{overall_confidence:.2f}"

    fieldnames = (
        ["company_name", "quarter", "doc_type"]
        + [ex["field_name"] for ex in fields if ex.get("field_name")]
        + ["score", "score_rationale", "overall_confidence"]
    )
    return row, fieldnames


def _write_xlsx(doc: dict[str, Any], path: Path) -> None:
    try:
        import openpyxl
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    except ImportError:
        return

    def fill(hex_color: str) -> PatternFill:
        return PatternFill(start_color=hex_color, end_color=hex_color, fill_type="solid")

    def font(bold: bool = False, color: str = "000000", size: int = 10) -> Font:
        return Font(bold=bold, color=color, size=size, name="Calibri")

    thin  = Side(style="thin",   color="D0D0D0")
    thick = Side(style="medium", color="B0B0B0")
    thin_border  = Border(bottom=thin,  left=thin,  right=thin,  top=thin)
    thick_bottom = Border(bottom=thick, left=thin,  right=thin,  top=thin)

    company      = doc.get("company_name") or "Unknown Company"
    quarter      = doc.get("quarter") or "—"
    doc_type     = (doc.get("doc_type") or "").replace("_", " ").title()
    score_label  = doc.get("score") or "—"
    score_rat    = doc.get("score_rationale") or "—"
    overall_conf = doc.get("overall_confidence")
    conf_pct     = f"{overall_conf:.0%}" if isinstance(overall_conf, float) else "—"

    fields = _extracted_fields(doc)

    field_headers = [_field_label(ex) for ex in fields]
    field_values  = [
        ex.get("human_readable") or ex.get("raw_value") or "—"
        for ex in fields
    ]

    report_headers = (
        ["Company Name", "Quarter", "Document Type"]
        + field_headers
        + ["Score", "Score Rationale", "Overall Confidence"]
    )
    n_cols = len(report_headers)
    score_col_idx = 3 + len(fields) + 1  # 1-based

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Report"

    # Row 1: title banner
    last_letter = openpyxl.utils.get_column_letter(n_cols)
    ws.merge_cells(f"A1:{last_letter}1")
    tc = ws.cell(row=1, column=1, value=f"{company}  ·  {quarter}  ·  {doc_type}")
    tc.fill      = fill(_STEEL_BLUE)
    tc.font      = font(bold=True, color=_WHITE, size=13)
    tc.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 26

    # Row 2: column headers — uniform dark blue for all fields
    for col, header in enumerate(report_headers, 1):
        c = ws.cell(row=2, column=col, value=header)
        c.fill      = fill(_DARK_BLUE)
        c.font      = font(bold=True, color=_WHITE)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border    = thick_bottom
    ws.row_dimensions[2].height = 30

    # Row 3: data values
    data = (
        [company, quarter, doc_type]
        + field_values
        + [score_label, score_rat, conf_pct]
    )
    score_fill_hex, score_font_hex = _SCORE_COLORS.get(score_label, (_WHITE, "000000"))

    for col, val in enumerate(data, 1):
        c = ws.cell(row=3, column=col, value=val)
        c.fill      = fill(_GREY_BG)
        c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        c.border    = thin_border

    sc = ws.cell(row=3, column=score_col_idx)
    sc.fill      = fill(score_fill_hex)
    sc.font      = font(bold=True, color=score_font_hex, size=11)
    sc.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[3].height = 22

    # Column widths
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 14
    ws.column_dimensions["C"].width = 16
    for i in range(4, 4 + len(fields)):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = 18
    ws.column_dimensions[openpyxl.utils.get_column_letter(score_col_idx)].width = 12
    ws.column_dimensions[openpyxl.utils.get_column_letter(score_col_idx + 1)].width = 40
    ws.column_dimensions[openpyxl.utils.get_column_letter(score_col_idx + 2)].width = 16
    ws.freeze_panes = "D3"

    # Sheet 2: Field Details (vertical audit trail)
    ws2 = wb.create_sheet("Field Details")
    for col_letter, width in [("A", 28), ("B", 18), ("C", 12), ("D", 16), ("E", 70)]:
        ws2.column_dimensions[col_letter].width = width

    ws2.merge_cells("A1:E1")
    t2 = ws2.cell(row=1, column=1, value=f"Field Details  —  {company}  ·  {quarter}")
    t2.fill      = fill(_DARK_BLUE)
    t2.font      = font(bold=True, color=_WHITE, size=12)
    t2.alignment = Alignment(horizontal="center", vertical="center")
    ws2.row_dimensions[1].height = 24

    for col, h in enumerate(["Metric", "Value", "Confidence", "Method", "Evidence Quote"], 1):
        c = ws2.cell(row=2, column=col, value=h)
        c.fill      = fill(_LIGHT_BLUE)
        c.font      = font(bold=True)
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border    = thick_bottom
    ws2.row_dimensions[2].height = 18

    for row_idx, ex in enumerate(fields, start=3):
        label  = _field_label(ex)
        value  = ex.get("human_readable") or ex.get("raw_value") or "—"
        conf_v = float(ex.get("confidence") or 0.0)
        meth   = ex.get("method") or "—"
        ev     = (ex.get("evidence_quote") or "—")[:400]
        row_bg = _GREY_BG if row_idx % 2 == 1 else _WHITE

        for col, v in enumerate([label, value, f"{conf_v:.0%}", meth, ev], 1):
            c2 = ws2.cell(row=row_idx, column=col, value=v)
            c2.fill      = fill(row_bg)
            c2.alignment = Alignment(horizontal="left", vertical="top", wrap_text=(col == 5))
            c2.border    = thin_border

        conf_cell = ws2.cell(row=row_idx, column=3)
        if conf_v >= 0.90:
            conf_cell.fill = fill(_GREEN_BG)
            conf_cell.font = font(bold=True, color=_GREEN_DARK)
        elif conf_v >= 0.75:
            conf_cell.fill = fill(_AMBER)
        elif conf_v > 0:
            conf_cell.fill = fill(_RED_BG)
            conf_cell.font = font(color=_RED_DARK)

        ws2.row_dimensions[row_idx].height = min(max(int(len(ev) / 70) * 14 + 18, 18), 80)

    ws2.freeze_panes = "B3"
    wb.save(str(path))


def _build_evidence_payload(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "document_id":        doc["id"],
        "company_name":       doc.get("company_name"),
        "quarter":            doc.get("quarter"),
        "doc_type":           doc.get("doc_type"),
        "sector":             doc.get("sector"),
        "score":              doc.get("score"),
        "score_rationale":    doc.get("score_rationale"),
        "overall_confidence": doc.get("overall_confidence"),
        "status":             doc["status"],
        "fields": [
            {
                "field_name":       ex["field_name"],
                "label":            ex.get("label"),
                "raw_value":        ex.get("raw_value"),
                "normalized_value": ex.get("normalized_value"),
                "human_readable":   ex.get("human_readable"),
                "unit":             ex.get("unit"),
                "period":           ex.get("period"),
                "confidence":       ex.get("confidence"),
                "method":           ex.get("method"),
                "status":           ex.get("status"),
                "evidence_quote":   ex.get("evidence_quote"),
                "evidence_ref":     ex.get("evidence_ref"),
                "alternatives":     ex.get("alternatives"),
            }
            for ex in doc.get("extractions", [])
        ],
    }


def write_document_registry_files(doc: dict[str, Any]) -> tuple[Path, Path, Path, Path]:
    """Write all four output files for a document. Returns (csv, xlsx, json, review_csv)."""
    base = _exports_path()
    doc_id = doc["id"]

    csv_path      = base / f"doc_{doc_id}_metrics.csv"
    xlsx_path     = base / f"doc_{doc_id}_metrics.xlsx"
    evidence_path = base / f"doc_{doc_id}_evidence.json"
    review_path   = base / f"doc_{doc_id}_review_flags.csv"

    # metrics.csv
    row, csv_fieldnames = _build_csv_row(doc)
    with csv_path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=csv_fieldnames)
        writer.writeheader()
        writer.writerow(row)

    # metrics.xlsx
    try:
        _write_xlsx(doc, xlsx_path)
    except Exception:
        logger.exception("XLSX write failed for doc %s", doc_id)

    # evidence.json
    with evidence_path.open("w", encoding="utf-8") as fp:
        json.dump(_build_evidence_payload(doc), fp, ensure_ascii=False, indent=2)

    # review_flags.csv
    review_fields = [
        ex for ex in doc.get("extractions", [])
        if ex.get("status") in {"None", "ambiguous", "needs_review"}
        or float(ex.get("confidence") or 0.0) < 0.75
    ]
    with review_path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(
            fp,
            fieldnames=["field_name", "status", "confidence", "raw_value", "evidence_quote", "evidence_ref"],
        )
        writer.writeheader()
        for ex in review_fields:
            writer.writerow({
                "field_name":     ex.get("field_name"),
                "status":         ex.get("status"),
                "confidence":     ex.get("confidence"),
                "raw_value":      ex.get("raw_value"),
                "evidence_quote": (ex.get("evidence_quote") or "")[:200],
                "evidence_ref":   ex.get("evidence_ref"),
            })

    return csv_path, xlsx_path, evidence_path, review_path
