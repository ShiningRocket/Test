"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import {
  getDocument,
  exportUrl,
  reviewDocument,
  evaluateDocument,
} from "@/lib/api";
import type { Document, ExtractionField, EvaluationResult } from "@/lib/api";

// ── Constants ─────────────────────────────────────────────────────────────────

const FIELD_LABELS: Record<string, string> = {
  total_revenue:          "Total Revenue",
  gross_profit:           "Gross Profit",
  earnings_per_share:     "EPS (Diluted, GAAP)",
  net_income:             "Net Income",
  operating_income:       "Operating Income",
  operating_margin:       "Operating Margin",
  gross_margin:           "Gross Margin",
  operating_expenses:     "Operating Expenses",
  buybacks_and_dividends: "Buybacks & Dividends",
  operating_cash_flow:    "Operating Cash Flow",
  free_cash_flow:         "Free Cash Flow",
};

const SCORE_STYLE: Record<string, { ring: string; text: string; bg: string }> = {
  Strong:   { ring: "border-emerald-700", text: "text-emerald-400", bg: "bg-emerald-950/40" },
  Positive: { ring: "border-green-700",   text: "text-green-400",   bg: "bg-green-950/40" },
  Neutral:  { ring: "border-zinc-700",    text: "text-zinc-400",    bg: "bg-zinc-800/40" },
  Negative: { ring: "border-orange-700",  text: "text-orange-400",  bg: "bg-orange-950/40" },
  Weak:     { ring: "border-red-700",     text: "text-red-400",     bg: "bg-red-950/40" },
};

const METHOD_LABELS: Record<string, string> = {
  table:            "Table",
  text:             "Text",
  regex:            "Regex",
  llm_verify:       "AI verified",
  llm_supplemental: "AI supplemental",
  derived:          "Derived",
  reviewed:         "Reviewed",
};

const SECTOR_LABELS: Record<string, string> = {
  financial:  "Financial",
  technology: "Technology",
  energy:     "Energy",
  general:    "General",
};

const IN_PROGRESS = new Set([
  "queued", "ingesting", "classifying", "extracting", "verifying", "scoring",
]);

const STEP_LABELS: Record<string, string> = {
  queued:      "Queued",
  ingesting:   "Reading document",
  classifying: "Classifying",
  extracting:  "Extracting metrics",
  verifying:   "AI verification",
  scoring:     "Computing score",
  completed:   "Complete",
  reviewed:    "Reviewed",
  failed:      "Failed",
};

const EXPORT_FORMATS = [
  { format: "xlsx"   as const, label: "Excel (XLSX)" },
  { format: "csv"    as const, label: "CSV" },
  { format: "json"   as const, label: "Evidence JSON" },
  { format: "review" as const, label: "Review flags CSV" },
];

// ── Helpers ───────────────────────────────────────────────────────────────────

function humanize(name: string): string {
  return name.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function fieldLabel(ex: ExtractionField): string {
  if (ex.label) return ex.label;
  return FIELD_LABELS[ex.field_name] ?? humanize(ex.field_name);
}

async function triggerDownload(
  documentId: string,
  format: "xlsx" | "csv" | "json" | "review"
) {
  const url = exportUrl(documentId, format);
  const prefix =
    format === "json" ? "evidence" : format === "review" ? "review_flags" : "metrics";
  const ext = format === "xlsx" ? "xlsx" : format === "json" ? "json" : "csv";
  const res = await fetch(url);
  if (!res.ok) throw new Error(`Export failed (${format})`);
  const blob = await res.blob();
  const href = URL.createObjectURL(blob);
  const a = Object.assign(document.createElement("a"), {
    href,
    download: `doc_${documentId}_${prefix}.${ext}`,
  });
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(href);
}

// ── Sub-components ────────────────────────────────────────────────────────────

function ConfidencePill({ value }: { value: number }) {
  const pct = Math.round(value * 100);
  const color =
    value >= 0.95 ? "text-emerald-400" : value >= 0.85 ? "text-amber-400" : "text-red-400";
  return (
    <span className={`font-mono text-xs tabular-nums ${color}`}>{pct}%</span>
  );
}

function StatusChip({ status }: { status: string }) {
  const styles: Record<string, string> = {
    extracted:    "bg-emerald-900/60 text-emerald-400",
    needs_review: "bg-amber-900/60 text-amber-400",
    ambiguous:    "bg-orange-900/60 text-orange-400",
    None:         "bg-red-900/60 text-red-400",
    not_disclosed:"bg-zinc-800 text-zinc-500",
  };
  const label =
    status === "not_disclosed" ? "N/A" :
    status === "None"          ? "None" :
    status;
  return (
    <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${styles[status] ?? "bg-zinc-800 text-zinc-400"}`}>
      {label}
    </span>
  );
}

function MetricRow({
  ex,
  evalDetail,
  reviewValue,
  onReviewChange,
}: {
  ex: ExtractionField;
  evalDetail?: { is_correct: boolean; error_ratio: number | null } | null;
  reviewValue: string;
  onReviewChange: (val: string) => void;
}) {
  return (
    <tr className="border-b border-zinc-800 last:border-0 hover:bg-zinc-800/30 transition-colors">
      <td className="px-5 py-3">
        <span className="text-sm font-medium text-zinc-200">{fieldLabel(ex)}</span>
      </td>
      <td className="px-4 py-3 text-sm tabular-nums text-zinc-300">
        {ex.human_readable ?? ex.raw_value ?? <span className="text-zinc-700">—</span>}
      </td>
      <td className="px-4 py-3">
        <ConfidencePill value={ex.confidence} />
      </td>
      <td className="px-4 py-3">
        <StatusChip status={ex.status} />
      </td>
      <td className="px-4 py-3 text-xs text-zinc-600">
        {ex.method ? (METHOD_LABELS[ex.method] ?? ex.method) : "—"}
      </td>
      <td className="px-4 py-3 max-w-[220px]">
        {ex.evidence_quote ? (
          <details className="group">
            <summary className="cursor-pointer list-none text-xs text-zinc-600 hover:text-zinc-400">
              {ex.evidence_ref ?? "View source"}
            </summary>
            <p className="mt-1.5 rounded-lg bg-zinc-800 px-2.5 py-2 text-xs leading-relaxed text-zinc-400">
              &ldquo;{ex.evidence_quote}&rdquo;
            </p>
          </details>
        ) : (
          <span className="text-zinc-800">—</span>
        )}
      </td>
      <td className="px-4 py-3">
        <input
          type="text"
          value={reviewValue}
          placeholder={ex.human_readable ?? ex.raw_value ?? "—"}
          onChange={(e) => onReviewChange(e.target.value)}
          className="w-28 rounded-md border border-zinc-700 bg-zinc-800 px-2 py-1 text-xs text-zinc-200 placeholder:text-zinc-600 focus:border-blue-500 focus:outline-none focus:ring-1 focus:ring-blue-500/40"
        />
      </td>
      <td className="px-4 py-3">
        {evalDetail != null ? (
          <span className={`text-xs font-medium ${evalDetail.is_correct ? "text-emerald-400" : "text-red-400"}`}>
            {evalDetail.is_correct ? "✓" : "✗"}
          </span>
        ) : null}
      </td>
    </tr>
  );
}

// ── Main page ─────────────────────────────────────────────────────────────────

export default function DocumentDetailPage() {
  const params = useParams();
  const documentId = String(params?.id ?? "");

  const [doc, setDoc] = useState<Document | null>(null);
  const [loading, setLoading] = useState(true);
  const [fetchError, setFetchError] = useState<string | null>(null);

  const [reviewEdits, setReviewEdits] = useState<Record<string, string>>({});
  const [reviewBusy, setReviewBusy] = useState(false);
  const [reviewMsg, setReviewMsg] = useState<string | null>(null);

  const [evalExpected, setEvalExpected] = useState<Record<string, string>>({});
  const [evalResult, setEvalResult] = useState<EvaluationResult | null>(null);
  const [evalBusy, setEvalBusy] = useState(false);

  const [exportBusy, setExportBusy] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  const [activeTab, setActiveTab] = useState<"metrics" | "review" | "evaluate">("metrics");

  const fetchDoc = useCallback(async () => {
    try {
      const d = await getDocument(documentId);
      setDoc(d);
      setFetchError(null);
      return d;
    } catch (e) {
      setFetchError(e instanceof Error ? e.message : "Failed to load document");
      return null;
    }
  }, [documentId]);

  useEffect(() => {
    if (!documentId) return;
    setLoading(true);
    fetchDoc().then(() => setLoading(false));
  }, [fetchDoc, documentId]);

  useEffect(() => {
    if (!doc || !IN_PROGRESS.has(doc.step)) return;
    const timer = setInterval(async () => {
      const d = await fetchDoc();
      if (d && !IN_PROGRESS.has(d.step)) clearInterval(timer);
    }, 2500);
    return () => clearInterval(timer);
  }, [doc?.step, fetchDoc]);

  async function submitReview() {
    if (!doc) return;
    setReviewBusy(true);
    setReviewMsg(null);
    try {
      const fields = doc.extractions.map((ex) => ({
        field_name:       ex.field_name,
        normalized_value: ex.normalized_value,
        raw_value:        reviewEdits[ex.field_name] ?? ex.raw_value,
        human_readable:   reviewEdits[ex.field_name] ?? ex.human_readable,
        unit:             ex.unit,
        period:           ex.period,
        status:           "extracted",
      }));
      const updated = await reviewDocument(documentId, fields);
      setDoc(updated);
      setReviewEdits({});
      setReviewMsg("Saved.");
    } catch (e) {
      setReviewMsg(e instanceof Error ? e.message : "Save failed");
    } finally {
      setReviewBusy(false);
    }
  }

  async function runEvaluation() {
    if (!doc) return;
    const fields = doc.extractions
      .filter((ex) => ex.field_name !== "buybacks_and_dividends")
      .map((ex) => ({
        field_name:     ex.field_name,
        expected_value: parseFloat(evalExpected[ex.field_name] ?? ""),
      }))
      .filter((f) => !isNaN(f.expected_value));
    if (!fields.length) return;
    setEvalBusy(true);
    try {
      setEvalResult(
        await evaluateDocument(documentId, { tolerance_ratio: 0.02, fields })
      );
    } finally {
      setEvalBusy(false);
    }
  }

  async function handleExport(format: "xlsx" | "csv" | "json" | "review") {
    setExportBusy(format);
    setExportError(null);
    try {
      await triggerDownload(documentId, format);
    } catch (e) {
      setExportError(e instanceof Error ? e.message : "Export failed");
    } finally {
      setExportBusy(null);
    }
  }

  // ── Loading / error states ────────────────────────────────────────────────

  if (loading) {
    return (
      <div className="flex min-h-[60vh] items-center justify-center">
        <div className="flex items-center gap-3 text-sm text-zinc-500">
          <span className="h-4 w-4 animate-spin rounded-full border-2 border-blue-500 border-t-transparent" />
          Loading…
        </div>
      </div>
    );
  }

  if (fetchError || !doc) {
    return (
      <div className="mx-auto max-w-2xl px-6 py-12">
        <div className="rounded-lg border border-red-800 bg-red-950/60 px-4 py-3 text-sm text-red-400">
          {fetchError ?? "Document not found."}
        </div>
        <Link href="/documents" className="mt-4 inline-block text-sm text-blue-400 hover:underline">
          ← Back to documents
        </Link>
      </div>
    );
  }

  const inProgress = IN_PROGRESS.has(doc.step);
  const canExport = doc.status === "completed" || doc.status === "needs_review";
  const score = doc.score;
  const scoreStyle = SCORE_STYLE[score ?? ""] ?? SCORE_STYLE["Neutral"];

  const evalDetails = evalResult
    ? Object.fromEntries(evalResult.details.map((d) => [d.field_name, d]))
    : {};

  return (
    <div className="mx-auto max-w-6xl px-6 py-8">

      {/* ── Header ── */}
      <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold text-zinc-100">
              {doc.company_name ?? `Document #${doc.id}`}
            </h1>
            {doc.quarter && (
              <span className="rounded-full bg-zinc-800 px-2.5 py-0.5 text-xs font-medium text-zinc-400">
                {doc.quarter}
              </span>
            )}
            {doc.doc_type && (
              <span className="rounded-md bg-indigo-900/60 px-2 py-0.5 text-xs font-medium text-indigo-400">
                {doc.doc_type === "prepared_report" ? "Prepared Report" : "Transcript"}
              </span>
            )}
            {doc.sector && doc.sector !== "general" && (
              <span className="rounded-md bg-teal-900/60 px-2 py-0.5 text-xs font-medium text-teal-400">
                {SECTOR_LABELS[doc.sector] ?? doc.sector}
              </span>
            )}
          </div>
          <p className="mt-1 text-sm text-zinc-600">
            {doc.filename}
            {doc.extraction_method && (
              <> · <span>{doc.extraction_method}</span></>
            )}
          </p>
        </div>

        {score && (
          <div className={`rounded-xl border px-5 py-3 text-center ${scoreStyle.ring} ${scoreStyle.bg}`}>
            <p className="text-xs font-medium uppercase tracking-wide text-zinc-500">Score</p>
            <p className={`text-2xl font-bold ${scoreStyle.text}`}>{score}</p>
            {doc.score_numeric != null && (
              <p className={`text-sm font-semibold tabular-nums ${scoreStyle.text}`}>
                {doc.score_numeric}/100
              </p>
            )}
            {doc.score_rationale && (
              <p className={`mt-1 max-w-[200px] text-xs opacity-60 ${scoreStyle.text}`}>
                {doc.score_rationale}
              </p>
            )}
          </div>
        )}
      </div>

      {/* ── Pipeline progress ── */}
      {inProgress && (
        <div className="mb-5 flex items-center gap-3 rounded-lg border border-blue-800 bg-blue-950/40 px-4 py-3 text-sm text-blue-400">
          <span className="h-4 w-4 animate-spin rounded-full border-2 border-blue-500 border-t-transparent" />
          <span>{STEP_LABELS[doc.step] ?? doc.step} — {doc.progress}%</span>
          <div className="ml-auto h-1.5 w-32 overflow-hidden rounded-full bg-blue-900">
            <div
              className="h-full rounded-full bg-blue-500 transition-all duration-500"
              style={{ width: `${doc.progress}%` }}
            />
          </div>
        </div>
      )}

      {/* ── Error ── */}
      {doc.status === "failed" && doc.error && (
        <div className="mb-5 rounded-lg border border-red-800 bg-red-950/60 px-4 py-3 text-sm text-red-400">
          <strong>Pipeline failed:</strong> {doc.error}
        </div>
      )}

      {/* ── Stats row ── */}
      {doc.overall_confidence != null && (
        <div className="mb-6 flex flex-wrap gap-4">
          <StatCard
            label="Method Confidence"
            value={`${Math.round(doc.overall_confidence * 100)}%`}
            sub={doc.overall_confidence >= 0.85 ? "Extraction method quality" : doc.overall_confidence >= 0.70 ? "Review recommended" : "Low — review values"}
            color={doc.overall_confidence >= 0.85 ? "emerald" : doc.overall_confidence >= 0.70 ? "amber" : "red"}
          />
          <StatCard
            label="Fields Extracted"
            value={String(doc.extractions.filter((e) => e.status === "extracted").length)}
            sub="from document"
            color="blue"
          />
        </div>
      )}

      {/* ── Tabs ── */}
      {doc.extractions.length > 0 && (
        <div className="mb-1 flex gap-1 border-b border-zinc-800">
          {(["metrics", "review", "evaluate"] as const).map((tab) => (
            <button
              key={tab}
              onClick={() => setActiveTab(tab)}
              className={`px-4 py-2.5 text-sm font-medium transition-colors ${
                activeTab === tab
                  ? "border-b-2 border-blue-500 text-blue-400"
                  : "text-zinc-500 hover:text-zinc-300"
              }`}
            >
              {tab === "metrics" ? "Metrics" : tab === "review" ? "Review" : "Accuracy vs Source"}
            </button>
          ))}
        </div>
      )}

      {/* ── Metrics tab — unified table of all extracted fields ── */}
      {activeTab === "metrics" && (
        (() => {
          const extracted = doc.extractions.filter((ex) => ex.status === "extracted");

          if (extracted.length === 0) {
            return (
              <div className="rounded-xl border border-zinc-800 bg-zinc-900 px-6 py-8 text-center text-sm text-zinc-600">
                No fields were extracted from this document.
              </div>
            );
          }

          return (
            <div className="overflow-hidden rounded-xl border border-zinc-800 bg-zinc-900">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-zinc-800 bg-zinc-800/50">
                    {["Field", "Value", "Method Confidence", "Status", "Method", "Evidence", "Edit", ""].map((h) => (
                      <th
                        key={h}
                        className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wide text-zinc-600"
                      >
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {extracted.map((ex) => (
                    <MetricRow
                      key={ex.field_name}
                      ex={ex}
                      evalDetail={evalDetails[ex.field_name]}
                      reviewValue={reviewEdits[ex.field_name] ?? ""}
                      onReviewChange={(val) =>
                        setReviewEdits((prev) => ({ ...prev, [ex.field_name]: val }))
                      }
                    />
                  ))}
                </tbody>
              </table>
            </div>
          );
        })()
      )}

      {/* ── Review tab ── */}
      {activeTab === "review" && (
        <div className="rounded-xl border border-zinc-800 bg-zinc-900 p-6">
          <p className="mb-5 text-sm text-zinc-500">
            Edit any value below and save to confirm corrections.
          </p>
          <div className="space-y-3">
            {doc.extractions
              .filter((ex) => ex.status === "extracted")
              .map((ex) => (
              <div key={ex.field_name} className="flex flex-wrap items-center gap-3">
                <span className="w-48 shrink-0 text-sm font-medium text-zinc-300">
                  {fieldLabel(ex)}
                </span>
                <input
                  type="text"
                  defaultValue={ex.human_readable ?? ex.raw_value ?? ""}
                  placeholder="—"
                  className="min-w-[180px] rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-1.5 text-sm text-zinc-200 placeholder:text-zinc-600 focus:border-blue-500 focus:outline-none focus:ring-1 focus:ring-blue-500/40"
                  onChange={(e) =>
                    setReviewEdits((prev) => ({ ...prev, [ex.field_name]: e.target.value }))
                  }
                />
                <StatusChip status={ex.status} />
                <ConfidencePill value={ex.confidence} />
              </div>
            ))}
          </div>
          <div className="mt-6 flex items-center gap-3">
            <button
              onClick={submitReview}
              disabled={reviewBusy}
              className="rounded-lg bg-blue-600 px-5 py-2 text-sm font-semibold text-white hover:bg-blue-500 disabled:opacity-40 transition-colors"
            >
              {reviewBusy ? "Saving…" : "Save review"}
            </button>
            {reviewMsg && (
              <span className="text-sm text-zinc-500">{reviewMsg}</span>
            )}
          </div>
        </div>
      )}

      {/* ── Evaluate tab ── */}
      {activeTab === "evaluate" && doc.status === "completed" && (
        <div className="rounded-xl border border-zinc-800 bg-zinc-900 p-6">
          <p className="mb-5 text-sm text-zinc-500">
            Enter the correct values from the source document. The system will compare them
            against what was extracted and report the percentage of fields that match within
            a 2% tolerance. A result of 90% or above meets the accuracy target.
          </p>
          <p className="mb-5 text-xs text-zinc-600">
            Note: Method Confidence (shown above) reflects how the value was found — table
            match, regex, or AI. It is not a measure of correctness. Use this tab to verify
            correctness against the original document.
          </p>
          <div className="space-y-3">
            {doc.extractions
              .filter((ex) => ex.status === "extracted" && ex.field_name !== "buybacks_and_dividends")
              .map((ex) => {
                const detail = evalDetails[ex.field_name];
                return (
                  <div key={ex.field_name} className="flex flex-wrap items-center gap-3">
                    <label className="w-48 shrink-0 text-sm text-zinc-300">
                      {fieldLabel(ex)}
                    </label>
                    <input
                      type="number"
                      step="any"
                      placeholder="Expected value…"
                      className="min-w-[200px] rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-1.5 text-sm text-zinc-200 placeholder:text-zinc-600 focus:border-blue-500 focus:outline-none focus:ring-1 focus:ring-blue-500/40"
                      value={evalExpected[ex.field_name] ?? ""}
                      onChange={(e) =>
                        setEvalExpected((prev) => ({ ...prev, [ex.field_name]: e.target.value }))
                      }
                    />
                    {detail && (
                      <span className={`text-xs font-semibold ${detail.is_correct ? "text-emerald-400" : "text-red-400"}`}>
                        {detail.is_correct ? "✓ Correct" : "✗ Wrong"}
                      </span>
                    )}
                  </div>
                );
              })}
          </div>
          <div className="mt-6 flex flex-wrap items-center gap-4">
            <button
              onClick={runEvaluation}
              disabled={evalBusy}
              className="rounded-lg bg-zinc-700 px-5 py-2 text-sm font-semibold text-zinc-100 hover:bg-zinc-600 disabled:opacity-40 transition-colors"
            >
              {evalBusy ? "Evaluating…" : "Run accuracy check"}
            </button>
            {evalResult && (
              <div
                className={`rounded-lg border px-4 py-2 text-sm font-medium ${
                  evalResult.meets_90_percent_target
                    ? "border-emerald-800 bg-emerald-950/60 text-emerald-400"
                    : "border-red-800 bg-red-950/60 text-red-400"
                }`}
              >
                {Math.round(evalResult.accuracy * 100)}% accuracy
                ({evalResult.correct_fields}/{evalResult.total_fields} fields)
                {evalResult.meets_90_percent_target ? " — meets 90% target" : " — below 90%"}
              </div>
            )}
          </div>
        </div>
      )}

      {/* ── Export ── */}
      {canExport && (
        <div className="mt-6 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
          <h2 className="mb-4 text-sm font-semibold text-zinc-400">Export</h2>
          <div className="flex flex-wrap gap-2">
            {EXPORT_FORMATS.map(({ format, label }) => (
              <button
                key={format}
                onClick={() => handleExport(format)}
                disabled={exportBusy === format}
                className="rounded-lg border border-zinc-700 bg-zinc-800 px-4 py-2 text-sm font-medium text-zinc-300 hover:bg-zinc-700 disabled:opacity-40 transition-colors"
              >
                {exportBusy === format ? "Downloading…" : label}
              </button>
            ))}
          </div>
          {exportError && (
            <p className="mt-2 text-xs text-red-400">{exportError}</p>
          )}
        </div>
      )}

      {/* ── Diagnostics ── */}
      <details className="mt-6">
        <summary className="cursor-pointer text-xs text-zinc-700 hover:text-zinc-500">
          Pipeline diagnostics
        </summary>
        <div className="mt-2 space-y-1 rounded-lg bg-zinc-900 px-4 py-3 font-mono text-xs text-zinc-600">
          <p>Source chars: {doc.source_text_chars ?? "—"}</p>
          <p>Extraction method: {doc.extraction_method ?? "—"}</p>
          <p>OpenAI model: {doc.openai_model_used ?? "not used"}</p>
          <p>Step: {STEP_LABELS[doc.step] ?? doc.step}</p>
          {doc.transcript_truncated_for_model && (
            <p className="text-amber-500">Document was truncated before sending to AI</p>
          )}
        </div>
      </details>

      <Link
        href="/documents"
        className="mt-6 inline-block text-sm text-zinc-600 hover:text-zinc-300 transition-colors"
      >
        ← All documents
      </Link>
    </div>
  );
}

// ── StatCard ──────────────────────────────────────────────────────────────────

const COLOR_MAP: Record<string, { bg: string; text: string; sub: string }> = {
  emerald: { bg: "bg-emerald-950/40 border border-emerald-800", text: "text-emerald-400", sub: "text-emerald-600" },
  amber:   { bg: "bg-amber-950/40 border border-amber-800",     text: "text-amber-400",   sub: "text-amber-600" },
  red:     { bg: "bg-red-950/40 border border-red-800",         text: "text-red-400",     sub: "text-red-600" },
  blue:    { bg: "bg-blue-950/40 border border-blue-800",       text: "text-blue-400",    sub: "text-blue-600" },
  indigo:  { bg: "bg-indigo-950/40 border border-indigo-800",   text: "text-indigo-400",  sub: "text-indigo-600" },
  purple:  { bg: "bg-purple-950/40 border border-purple-800",   text: "text-purple-400",  sub: "text-purple-600" },
  teal:    { bg: "bg-teal-950/40 border border-teal-800",       text: "text-teal-400",    sub: "text-teal-600" },
};

function StatCard({
  label,
  value,
  sub,
  color,
}: {
  label: string;
  value: string;
  sub: string;
  color: string;
}) {
  const c = COLOR_MAP[color] ?? COLOR_MAP["blue"];
  return (
    <div className={`rounded-xl px-5 py-3.5 ${c.bg}`}>
      <p className="text-xs font-medium text-zinc-500">{label}</p>
      <p className={`mt-0.5 text-xl font-bold tabular-nums ${c.text}`}>{value}</p>
      <p className={`text-xs ${c.sub}`}>{sub}</p>
    </div>
  );
}
