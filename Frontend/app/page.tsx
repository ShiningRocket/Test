import Link from "next/link";
import { getHealth } from "@/lib/api";

export default async function Home() {
  let health: Awaited<ReturnType<typeof getHealth>> | null = null;
  let offline = false;

  try {
    health = await getHealth();
  } catch {
    offline = true;
  }

  return (
    <div className="mx-auto max-w-6xl px-6 py-12">
      {/* Hero */}
      <div className="mb-10">
        <h1 className="text-3xl font-bold tracking-tight text-zinc-100">
          Earnings Document Extractor
        </h1>
        <p className="mt-2 text-base text-zinc-400">
          Upload earnings transcripts or prepared reports — get structured financial data in seconds.
        </p>
      </div>

      {/* Actions + status */}
      <div className="mb-10 flex flex-wrap items-center gap-4">
        <Link
          href="/upload"
          className="rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-blue-500 transition-colors"
        >
          Upload document
        </Link>
        <Link
          href="/documents"
          className="rounded-lg border border-zinc-700 bg-zinc-900 px-5 py-2.5 text-sm font-medium text-zinc-300 hover:bg-zinc-800 transition-colors"
        >
          View all documents
        </Link>

        {offline ? (
          <span className="ml-auto flex items-center gap-1.5 rounded-full border border-amber-700 bg-amber-950 px-3 py-1 text-xs font-medium text-amber-400">
            <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
            Backend offline
          </span>
        ) : health ? (
          <span className="ml-auto flex items-center gap-1.5 rounded-full border border-emerald-800 bg-emerald-950 px-3 py-1 text-xs font-medium text-emerald-400">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
            Backend connected
            {health.openai_configured && (
              <span className="ml-1 text-emerald-500">· {health.openai_model}</span>
            )}
          </span>
        ) : null}
      </div>

      {health && !health.openai_configured && (
        <div className="mb-8 rounded-lg border border-amber-800 bg-amber-950/60 px-4 py-3 text-sm text-amber-300">
          <strong>LLM fallback disabled.</strong> Set{" "}
          <code className="rounded bg-zinc-800 px-1 font-mono text-xs text-zinc-300">OPENAI_API_KEY</code>{" "}
          in{" "}
          <code className="rounded bg-zinc-800 px-1 font-mono text-xs text-zinc-300">Backend/.env</code>{" "}
          to enable AI-assisted extraction for missing fields.
        </div>
      )}

      <div className="grid gap-6 md:grid-cols-2">
        {/* Pipeline steps */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900 p-6">
          <h2 className="mb-4 text-xs font-semibold uppercase tracking-wide text-zinc-500">
            Extraction Pipeline
          </h2>
          <ol className="space-y-3">
            {STEPS.map((step) => (
              <li key={step.n} className="flex gap-3">
                <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-blue-900 text-xs font-semibold text-blue-400">
                  {step.n}
                </span>
                <div>
                  <p className="text-sm font-medium text-zinc-200">{step.label}</p>
                  <p className="text-xs text-zinc-500">{step.desc}</p>
                </div>
              </li>
            ))}
          </ol>
        </div>

        {/* Output fields */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900 p-6">
          <h2 className="mb-4 text-xs font-semibold uppercase tracking-wide text-zinc-500">
            Output Fields
          </h2>
          <p className="mb-4 text-sm text-zinc-400">
            Fields are extracted dynamically from each document. Only fields
            that are actually present in a given document appear in the output.
          </p>
          <div className="space-y-3">
            {OUTPUT_CATEGORIES.map((cat) => (
              <div key={cat.label}>
                <p className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-zinc-600">
                  {cat.label}
                </p>
                <div className="flex flex-wrap gap-2">
                  {cat.fields.map((f) => (
                    <span
                      key={f}
                      className="rounded-md bg-zinc-800 px-2.5 py-1 text-xs text-zinc-300"
                    >
                      {f}
                    </span>
                  ))}
                </div>
              </div>
            ))}
          </div>
          <div className="mt-5 rounded-lg bg-zinc-800 px-3 py-2.5 text-xs text-zinc-500">
            GAAP values are always preferred when both GAAP and non-GAAP figures appear.
            Supplemental company-type-specific fields are appended automatically.
          </div>
        </div>
      </div>

      {/* Confidence legend */}
      <div className="mt-6 rounded-xl border border-zinc-800 bg-zinc-900 p-6">
        <h2 className="mb-4 text-xs font-semibold uppercase tracking-wide text-zinc-500">
          Confidence Levels
        </h2>
        <div className="flex flex-wrap gap-3">
          {CONFIDENCE_LEVELS.map((c) => (
            <div key={c.label} className="flex items-center gap-2 text-sm">
              <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${c.style}`}>
                {c.pct}
              </span>
              <span className="text-zinc-400">{c.label}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

const STEPS = [
  { n: "1", label: "Ingestion",                desc: "pdfplumber extracts text and tables from the document." },
  { n: "2", label: "Classification",           desc: "Heuristic routes to prepared report or transcript path." },
  { n: "3", label: "Deterministic Extraction", desc: "Table-first (reports) or regex-first (transcripts)." },
  { n: "4", label: "LLM Verification",         desc: "OpenAI fills any fields still missing after deterministic extraction." },
  { n: "5", label: "Derived Metrics",          desc: "Operating margin and gross margin computed from source fields when not stated." },
  { n: "6", label: "Investor Score",           desc: "Rule-based score: Strong / Positive / Neutral / Negative / Weak + 0–100." },
  { n: "7", label: "Export",                   desc: "XLSX, CSV, evidence JSON, and review flags CSV." },
];

const OUTPUT_CATEGORIES = [
  {
    label: "Metadata",
    fields: ["Company Name", "Quarter", "Document Type", "Sector"],
  },
  {
    label: "Standard financial metrics (GAAP preferred)",
    fields: [
      "Total Revenue", "Gross Profit", "Net Income", "EPS (Diluted)",
      "Operating Income", "Operating Margin", "Gross Margin",
      "Operating Expenses", "Buybacks & Dividends",
      "Operating Cash Flow", "Free Cash Flow",
    ],
  },
  {
    label: "Supplemental — identified per document",
    fields: [
      "RoTCE / RoE", "Net Interest Margin", "Efficiency Ratio",
      "CET1 Ratio", "Cloud Revenue", "ARR", "EBITDA", "and more…",
    ],
  },
  {
    label: "Investor score",
    fields: ["Score label (Strong → Weak)", "Numeric score (0–100)", "Score rationale"],
  },
];

const CONFIDENCE_LEVELS = [
  { pct: "100%", label: "GAAP table, exact alias",  style: "bg-emerald-900 text-emerald-400" },
  { pct: "95%",  label: "Table / text-line match",  style: "bg-green-900 text-green-400" },
  { pct: "90%",  label: "Regex match (transcript)", style: "bg-teal-900 text-teal-400" },
  { pct: "85%",  label: "Derived / non-GAAP",       style: "bg-violet-900 text-violet-400" },
  { pct: "80%",  label: "LLM verified",             style: "bg-blue-900 text-blue-400" },
];
