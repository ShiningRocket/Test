const SERVER_API_BASE_URL = process.env.INTERNAL_API_BASE_URL ?? "http://localhost:8000";
const CLIENT_API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export type HealthResponse = {
  status: string;
  openai_configured: boolean;
  openai_model: string;
  openai_chunk_chars?: number;
  storage: string;
  version?: string;
};

function getApiBaseUrl(): string {
  return typeof window === "undefined" ? SERVER_API_BASE_URL : CLIENT_API_BASE_URL;
}

async function apiFetch(path: string, init?: RequestInit): Promise<Response> {
  const baseUrl = getApiBaseUrl();
  try {
    return await fetch(`${baseUrl}${path}`, init);
  } catch (error) {
    const message = error instanceof Error ? error.message : "Unknown error";
    throw new Error(`Cannot connect to backend at ${baseUrl}. ${message}`);
  }
}

// ── Shared types ────────────────────────────────────────────────────────────

export type ExtractionField = {
  id: number;
  field_name: string;
  label: string | null;          // human-readable name for dynamic fields
  raw_value: string | null;
  normalized_value: number | null;
  human_readable: string | null;
  unit: string | null;
  period: string | null;
  confidence: number;
  evidence_quote: string | null;
  evidence_ref: string | null;
  method: string | null;
  status: string;
  alternatives: Record<string, unknown>[] | null;
};

/** Full document detail returned by GET /documents/{id} */
export type Document = {
  id: number;
  filename: string | null;
  company_name: string | null;
  quarter: string | null;
  doc_type: "prepared_report" | "transcript" | null;
  sector: "financial" | "technology" | "energy" | "general" | null;
  score: "Strong" | "Positive" | "Neutral" | "Negative" | "Weak" | null;
  score_numeric: number | null;
  score_rationale: string | null;
  overall_confidence: number | null;
  status: string;
  step: string;
  progress: number;
  error: string | null;
  created_at: string;
  updated_at: string;
  extractions: ExtractionField[];
  extraction_method: string | null;
  openai_model_used: string | null;
  source_text_chars: number | null;
  transcript_truncated_for_model: boolean | null;
};

/** Summary row returned by GET /documents */
export type DocumentSummary = {
  id: number;
  filename: string | null;
  company_name: string | null;
  quarter: string | null;
  doc_type: "prepared_report" | "transcript" | null;
  score: "Strong" | "Positive" | "Neutral" | "Negative" | "Weak" | null;
  score_numeric: number | null;
  overall_confidence: number | null;
  status: string;
  step: string;
  progress: number;
  created_at: string;
  updated_at: string;
  extraction_method: string | null;
};

export type EvaluationResult = {
  document_id: number;
  accuracy: number;
  total_fields: number;
  correct_fields: number;
  meets_90_percent_target: boolean;
  details: Array<{
    field_name: string;
    predicted: number | null;
    expected: number;
    is_correct: boolean;
    error_ratio: number | null;
  }>;
};

// ── API functions ────────────────────────────────────────────────────────────

export async function getHealth(): Promise<HealthResponse> {
  const res = await apiFetch("/health", { cache: "no-store" });
  if (!res.ok) throw new Error("Backend health check failed");
  return res.json();
}

export async function getDocuments(): Promise<DocumentSummary[]> {
  const res = await apiFetch("/documents", { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to load documents");
  return res.json();
}

export async function getDocument(documentId: string): Promise<Document> {
  const res = await apiFetch(`/documents/${documentId}`, { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to load document");
  return res.json();
}

export async function uploadDocument(
  formData: FormData
): Promise<{ document_id: number; status: string }> {
  const res = await apiFetch("/documents", {
    method: "POST",
    body: formData,
  });
  if (!res.ok) throw new Error("Upload failed");
  return res.json();
}

export async function reviewDocument(
  documentId: string,
  fields: Array<{
    field_name: string;
    normalized_value: number | null;
    raw_value: string | null;
    human_readable: string | null;
    unit: string | null;
    period: string | null;
    status: string;
  }>
): Promise<Document> {
  const res = await apiFetch(`/documents/${documentId}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ fields }),
  });
  if (!res.ok) throw new Error("Review submission failed");
  return res.json();
}

export function exportUrl(
  documentId: string,
  format: "xlsx" | "csv" | "json" | "review" = "xlsx"
): string {
  return `${getApiBaseUrl()}/documents/${documentId}/export?format=${format}`;
}

export async function evaluateDocument(
  documentId: string,
  payload: {
    tolerance_ratio: number;
    fields: Array<{ field_name: string; expected_value: number }>;
  }
): Promise<EvaluationResult> {
  const res = await apiFetch(`/documents/${documentId}/evaluate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("Evaluation failed");
  return res.json();
}
