import { getDocuments } from "@/lib/api";
import Link from "next/link";

const SCORE_DOT: Record<string, string> = {
  Strong:   "bg-emerald-500",
  Positive: "bg-green-400",
  Neutral:  "bg-zinc-500",
  Negative: "bg-orange-400",
  Weak:     "bg-red-500",
};

const SCORE_TEXT: Record<string, string> = {
  Strong:   "text-emerald-400",
  Positive: "text-green-400",
  Neutral:  "text-zinc-400",
  Negative: "text-orange-400",
  Weak:     "text-red-400",
};

const STATUS_BADGE: Record<string, string> = {
  completed:    "bg-emerald-900/60 text-emerald-400 border-emerald-800",
  needs_review: "bg-amber-900/60 text-amber-400 border-amber-800",
  failed:       "bg-red-900/60 text-red-400 border-red-800",
  queued:       "bg-zinc-800 text-zinc-400 border-zinc-700",
  ingesting:    "bg-blue-900/60 text-blue-400 border-blue-800",
  classifying:  "bg-indigo-900/60 text-indigo-400 border-indigo-800",
  extracting:   "bg-violet-900/60 text-violet-400 border-violet-800",
  verifying:    "bg-sky-900/60 text-sky-400 border-sky-800",
  scoring:      "bg-purple-900/60 text-purple-400 border-purple-800",
};

const DOC_TYPE_LABEL: Record<string, string> = {
  prepared_report: "Report",
  transcript:      "Transcript",
};

export default async function DocumentsPage() {
  let documents: Awaited<ReturnType<typeof getDocuments>> = [];
  let loadError: string | null = null;

  try {
    documents = await getDocuments();
  } catch (err) {
    loadError = err instanceof Error ? err.message : "Failed to load documents";
  }

  return (
    <div className="mx-auto max-w-6xl px-6 py-10">
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold text-zinc-100">Documents</h1>
          {documents.length > 0 && (
            <p className="mt-0.5 text-sm text-zinc-500">
              {documents.length} document{documents.length !== 1 ? "s" : ""}
            </p>
          )}
        </div>
        <Link
          href="/upload"
          className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-500 transition-colors"
        >
          Upload document
        </Link>
      </div>

      {loadError && (
        <div className="mb-6 rounded-lg border border-red-800 bg-red-950/60 px-4 py-3 text-sm text-red-400">
          {loadError}
        </div>
      )}

      <div className="overflow-hidden rounded-xl border border-zinc-800 bg-zinc-900">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-zinc-800 bg-zinc-800/50">
              {["Company", "Period", "Type", "Score", "Confidence", "Status", ""].map((h) => (
                <th
                  key={h}
                  className="px-5 py-3 text-left text-xs font-semibold uppercase tracking-wide text-zinc-500"
                >
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-zinc-800">
            {documents.map((doc) => (
              <tr key={doc.id} className="group hover:bg-zinc-800/40 transition-colors">
                <td className="px-5 py-3.5">
                  <p className="font-medium text-zinc-100">
                    {doc.company_name ?? `Document #${doc.id}`}
                  </p>
                  {doc.filename && (
                    <p
                      className="mt-0.5 max-w-[180px] truncate text-xs text-zinc-600"
                      title={doc.filename}
                    >
                      {doc.filename}
                    </p>
                  )}
                </td>

                <td className="px-4 py-3.5 text-zinc-400">
                  {doc.quarter ?? <span className="text-zinc-700">—</span>}
                </td>

                <td className="px-4 py-3.5">
                  {doc.doc_type ? (
                    <span className="rounded-md bg-indigo-900/60 px-2 py-0.5 text-xs font-medium text-indigo-400">
                      {DOC_TYPE_LABEL[doc.doc_type] ?? doc.doc_type}
                    </span>
                  ) : (
                    <span className="text-zinc-700">—</span>
                  )}
                </td>

                <td className="px-4 py-3.5">
                  {doc.score ? (
                    <div className="flex items-center gap-1.5">
                      <span className={`h-2 w-2 rounded-full ${SCORE_DOT[doc.score] ?? "bg-zinc-500"}`} />
                      <span className={`font-medium ${SCORE_TEXT[doc.score] ?? "text-zinc-400"}`}>
                        {doc.score}
                      </span>
                    </div>
                  ) : (
                    <span className="text-zinc-700">—</span>
                  )}
                </td>

                <td className="px-4 py-3.5">
                  {doc.overall_confidence != null ? (
                    <ConfidenceBar value={doc.overall_confidence} />
                  ) : (
                    <span className="text-zinc-700">—</span>
                  )}
                </td>

                <td className="px-4 py-3.5">
                  <span
                    className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                      STATUS_BADGE[doc.status] ?? "bg-zinc-800 text-zinc-400 border-zinc-700"
                    }`}
                  >
                    {doc.status.replace(/_/g, " ")}
                  </span>
                </td>

                <td className="px-4 py-3.5 text-right">
                  <Link
                    href={`/documents/${doc.id}`}
                    className="rounded-md border border-zinc-700 bg-zinc-800 px-3 py-1.5 text-xs font-medium text-zinc-300 opacity-0 group-hover:opacity-100 hover:bg-zinc-700 transition-all"
                  >
                    Open →
                  </Link>
                </td>
              </tr>
            ))}

            {!loadError && documents.length === 0 && (
              <tr>
                <td colSpan={7} className="px-5 py-16 text-center">
                  <p className="text-sm text-zinc-500">No documents yet.</p>
                  <Link
                    href="/upload"
                    className="mt-3 inline-block rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-500"
                  >
                    Upload your first document
                  </Link>
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function ConfidenceBar({ value }: { value: number }) {
  const pct = Math.round(value * 100);
  const color =
    value >= 0.95 ? "bg-emerald-500" : value >= 0.85 ? "bg-amber-400" : "bg-red-500";

  return (
    <div className="flex items-center gap-2">
      <div className="h-1.5 w-16 overflow-hidden rounded-full bg-zinc-700">
        <div className={`h-full rounded-full ${color}`} style={{ width: `${pct}%` }} />
      </div>
      <span
        className={`text-xs font-medium tabular-nums ${
          value >= 0.95 ? "text-emerald-400" : value >= 0.85 ? "text-amber-400" : "text-red-400"
        }`}
      >
        {pct}%
      </span>
    </div>
  );
}
