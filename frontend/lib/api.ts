import { auth } from "./firebase";
import type { PipelineResult, CaseSummary, QualityReport } from "./types";

// Requests go through /api/* which next.config.mjs rewrites to the FastAPI
// backend at localhost:8000 in dev. In production, set NEXT_PUBLIC_API_BASE
// or configure your reverse proxy the same way.

async function authFetch(url: string, init: RequestInit = {}) {
  const token = await auth.currentUser?.getIdToken();
  if (!token) throw new Error("Please sign in again.");
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${token}`);
  return fetch(url, { ...init, headers });
}

export async function analyzeDocuments(files: File[]): Promise<PipelineResult> {
  const form = new FormData();
  files.forEach((f) => form.append("files", f));
  const res = await authFetch("/api/analyze", { method: "POST", body: form });
  if (!res.ok) throw new Error(`Analyze failed: ${res.status} ${await res.text()}`);
  return res.json();
}

export async function getCase(caseId: string): Promise<PipelineResult> {
  const res = await authFetch(`/api/cases/${caseId}`);
  if (!res.ok) throw new Error(`Case not found: ${caseId}`);
  return res.json();
}

export async function listCases(): Promise<CaseSummary[]> {
  const res = await authFetch("/api/cases");
  if (!res.ok) throw new Error("Failed to list cases");
  return res.json();
}

export async function getQualityReport(): Promise<QualityReport> {
  const res = await authFetch("/api/feedback/quality-report");
  if (!res.ok) throw new Error("Failed to load quality report");
  return res.json();
}

export async function submitCorrection(payload: {
  case_id: string;
  code: string;
  original_ai_decision: string;
  human_correction: string;
  reason_for_correction: string;
  specialty?: string;
  department?: string;
  reviewer?: string;
}): Promise<void> {
  const res = await authFetch("/api/feedback/correction", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("Failed to submit correction");
}

export async function downloadExport(caseId: string, format: "json" | "pdf" | "excel"): Promise<void> {
  const res = await authFetch(`/api/cases/${caseId}/export/${format}`);
  if (!res.ok) throw new Error(`Export failed: ${res.status}`);
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = `case_${caseId}.${format === "excel" ? "xlsx" : format}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
