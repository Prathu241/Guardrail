// Thin client for the MAVRYX API. The Agnes key lives on the server only.
/* eslint-disable @typescript-eslint/no-explicit-any */
export type Json = any;

export class ApiError extends Error {}

async function req(method: string, path: string, body?: unknown): Promise<Json> {
  const r = await fetch(path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await r.text();
  const data = text ? JSON.parse(text) : null;
  if (!r.ok) {
    const d = data?.detail;
    throw new ApiError(typeof d === "string" ? d : JSON.stringify(d ?? r.statusText));
  }
  return data;
}

export const api = {
  meta: () => req("GET", "/api/meta"),
  drills: () => req("GET", "/api/drills"),
  newDrill: (b: Json = {}) => req("POST", "/api/drills", b),
  drill: (id: string) => req("GET", `/api/drills/${id}`),
  addReport: (id: string, text: string, source: string, received_at?: number) =>
    req("POST", `/api/drills/${id}/reports`, { text, source, received_at }),
  extract: (rid: string, mode: "agnes" | "rules") => req("POST", `/api/reports/${rid}/extract`, { mode }),
  manualClaim: (rid: string, fields: Json, quote?: string) => req("POST", `/api/reports/${rid}/claims`, { fields, quote }),
  editClaim: (cid: string, fields: Json) => req("PATCH", `/api/claims/${cid}`, { fields }),
  confirm: (cid: string, deadline?: number) => req("POST", `/api/claims/${cid}/confirm`, { deadline }),
  reject: (cid: string, note = "") => req("POST", `/api/claims/${cid}/reject`, { note }),
  removeNeed: (id: string, nid: string) => req("DELETE", `/api/drills/${id}/needs/${nid}`),
  reconcile: (id: string, use_agnes: boolean) => req("POST", `/api/drills/${id}/reconcile`, { use_agnes }),
  resolve: (kid: string, action: string, keep_claim_id?: string) =>
    req("POST", `/api/conflicts/${kid}/resolve`, { action, keep_claim_id }),
  plans: (id: string, reserve?: { reserve_vehicle: string; reserve_until: number }) =>
    req("POST", `/api/drills/${id}/plans`, reserve ?? {}),
  author: (text: string) => req("POST", "/api/author", { text }),
  createFromDraft: (draftId: string, draft?: Json) => req("POST", `/api/author/${draftId}/create`, { draft }),
  editPlan: (pid: string, trips: Json[], note: string) => req("POST", `/api/plans/${pid}/edit`, { trips, note }),
  decide: (pid: string, decision: "approve" | "reject", note: string) =>
    req("POST", `/api/plans/${pid}/decision`, { decision, note }),
  advance: (id: string, to: number) => req("POST", `/api/drills/${id}/advance`, { to }),
  road: (id: string, edge_id: string, open: boolean) => req("POST", `/api/drills/${id}/roads`, { edge_id, open }),
  simulate: (id: string, seed: number) => req("POST", `/api/drills/${id}/simulate`, { seed }),
  explain: (sid: string) => req("POST", `/api/sims/${sid}/explain`),
  fault: (mode: string) => req("POST", "/api/agnes/fault", { mode }),
  benchmark: () => req("GET", "/api/benchmark"),
};
