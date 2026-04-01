"use client";

import { FormEvent, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { exportUrl, getDocument, uploadDocument } from "@/lib/api";

const IN_PROGRESS = new Set([
  "queued", "ingesting", "classifying", "extracting", "verifying", "scoring",
]);

const STEP_LABELS: Record<string, string> = {
  queued:      "Queued",
  ingesting:   "Reading document",
  classifying: "Classifying document",
  extracting:  "Extracting metrics",
  verifying:   "Verifying with AI",
  scoring:     "Computing score",
  completed:   "Complete",
  failed:      "Failed",
};

async function triggerDownload(documentId: number, format: "xlsx" | "csv" | "json") {
  const url = exportUrl(String(documentId), format);
  const prefix = format === "json" ? "evidence" : "metrics";
  const ext = format === "json" ? "json" : format;
  const res = await fetch(url);
  if (!res.ok) return;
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

export default function UploadPage() {
  const router = useRouter();
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [step, setStep] = useState<string>("");
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState<string | null>(null);

  function handleFileDrop(e: React.DragEvent) {
    e.preventDefault();
    setDragging(false);
    const dropped = e.dataTransfer.files[0];
    if (dropped) setFile(dropped);
  }

  function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const selected = e.target.files?.[0];
    if (selected) setFile(selected);
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!file) return;

    setBusy(true);
    setError(null);
    setStep("queued");
    setProgress(0);

    try {
      const formData = new FormData();
      formData.append("file", file);

      const { document_id } = await uploadDocument(formData);

      while (true) {
        const doc = await getDocument(String(document_id));
        setStep(doc.step);
        setProgress(doc.progress);

        if (!IN_PROGRESS.has(doc.step)) {
          if (doc.status === "failed") throw new Error(doc.error ?? "Pipeline failed");
          break;
        }
        await new Promise((r) => setTimeout(r, 2000));
      }

      // Trigger XLSX download — browsers block multiple programmatic downloads,
      // so we only auto-download the primary file. CSV/JSON are available on the detail page.
      await triggerDownload(document_id, "xlsx");

      router.push(`/documents/${document_id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
      setBusy(false);
    }
  }

  const isValidType = file ? /\.(pdf|txt|md|docx)$/i.test(file.name) : true;

  return (
    <div className="mx-auto max-w-xl px-6 py-12">
      <div className="mb-8">
        <h1 className="text-xl font-semibold text-zinc-100">Upload document</h1>
        <p className="mt-1 text-sm text-zinc-500">
          Earnings call transcript or prepared report. PDF, DOCX, TXT, or MD.
        </p>
      </div>

      <form onSubmit={onSubmit} className="space-y-5">
        <div
          className={`relative cursor-pointer rounded-xl border-2 border-dashed px-6 py-10 text-center transition-colors ${
            dragging
              ? "border-blue-500 bg-blue-950/30"
              : file
              ? "border-blue-700 bg-blue-950/20"
              : "border-zinc-700 bg-zinc-900 hover:border-zinc-500"
          }`}
          onClick={() => fileInputRef.current?.click()}
          onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
          onDragLeave={() => setDragging(false)}
          onDrop={handleFileDrop}
        >
          <input
            ref={fileInputRef}
            type="file"
            name="file"
            accept=".pdf,.txt,.md,.docx"
            className="hidden"
            onChange={handleFileChange}
          />

          {file ? (
            <div className="flex flex-col items-center gap-2">
              <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-blue-900">
                <FileIcon />
              </div>
              <p className="text-sm font-medium text-zinc-200">{file.name}</p>
              <p className="text-xs text-zinc-500">{(file.size / 1024).toFixed(0)} KB</p>
              {!isValidType && (
                <p className="text-xs text-red-400">Unsupported file type</p>
              )}
            </div>
          ) : (
            <div className="flex flex-col items-center gap-2">
              <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-zinc-800">
                <UploadIcon />
              </div>
              <p className="text-sm font-medium text-zinc-300">
                Drop a file here, or click to browse
              </p>
              <p className="text-xs text-zinc-600">PDF · DOCX · TXT · MD</p>
            </div>
          )}
        </div>

        <button
          type="submit"
          disabled={busy || !file || !isValidType}
          className="w-full rounded-lg bg-blue-600 py-2.5 text-sm font-semibold text-white hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-40 transition-colors"
        >
          {busy ? "Processing…" : "Upload & extract"}
        </button>
      </form>

      {busy && (
        <div className="mt-6 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
          <div className="mb-3 flex items-center justify-between text-sm">
            <span className="font-medium text-zinc-300">{STEP_LABELS[step] ?? step}</span>
            <span className="tabular-nums text-zinc-500">{progress}%</span>
          </div>
          <div className="h-1.5 overflow-hidden rounded-full bg-zinc-800">
            <div
              className="h-full rounded-full bg-blue-500 transition-all duration-500"
              style={{ width: `${progress}%` }}
            />
          </div>
          <p className="mt-3 text-xs text-zinc-600">
            XLSX will download automatically when complete.
          </p>
        </div>
      )}

      {error && (
        <div className="mt-5 rounded-lg border border-red-800 bg-red-950/60 px-4 py-3 text-sm text-red-400">
          {error}
        </div>
      )}
    </div>
  );
}

function UploadIcon() {
  return (
    <svg width="20" height="20" viewBox="0 0 20 20" fill="none" className="text-zinc-500">
      <path
        d="M10 13V7M10 7L7.5 9.5M10 7L12.5 9.5"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M3.5 13.5C2.12 13.5 1 12.38 1 11C1 9.74 1.9 8.7 3.1 8.52C3.04 8.26 3 7.99 3 7.71C3 5.67 4.67 4 6.71 4C7.79 4 8.76 4.46 9.44 5.2C9.94 4.47 10.77 4 11.71 4C13.24 4 14.5 5.26 14.5 6.79C14.5 6.86 14.5 6.93 14.49 7C15.91 7.22 17 8.46 17 9.95C17 11.57 15.69 12.9 14.07 12.97"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
    </svg>
  );
}

function FileIcon() {
  return (
    <svg width="20" height="20" viewBox="0 0 20 20" fill="none" className="text-blue-400">
      <path
        d="M11 2H5C4.45 2 4 2.45 4 3V17C4 17.55 4.45 18 5 18H15C15.55 18 16 17.55 16 17V7L11 2Z"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinejoin="round"
      />
      <path d="M11 2V7H16" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
      <path d="M7 11H13M7 14H11" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}
