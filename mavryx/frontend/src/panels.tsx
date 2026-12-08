import { Fragment, useEffect, useMemo, useState } from "react";
import { api, type Json } from "./api";
import type { Ctx } from "./App";

const NEED_TYPES = ["rescue", "medical", "food", "water"];
const URGENCIES = ["critical", "high", "medium", "low"];
const UNIT: Record<string, string> = { rescue: "crews", medical: "teams", food: "kits", water: "litres" };

function Status({ s }: { s: string }) {
  return <span className={"status " + s}>{s.replace("_", " ")}</span>;
}

// ------------------------------------------------------------------ Drill

export function DrillPanel({ ctx }: { ctx: Ctx }) {
  const { st, run } = ctx;
  const d = st.drill;
  const scn = d.scenario;
  const [to, setTo] = useState<number>(d.clock + 15);
  useEffect(() => setTo(st.upcoming_events[0]?.at ?? d.clock + 15), [d.clock, st.upcoming_events]);
  const zone = (id: string) => scn.places.find((p: Json) => p.id === id)?.name ?? id;

  return (
    <div>
      <h2>{d.name}</h2>
      <p className="muted">Synthetic {d.hazard ?? "earthquake"} scenario. Resources below are what the planner may use; it never double-books them.
        {d.hazard === "flood" && " Roads flood as the river rises; flooded streets become waterways that only boats can use."}
        {d.hazard === "cyclone" && " No vehicle may move during the landfall window; plans are made around it."}</p>
      {(scn.halts ?? []).map((h: Json, i: number) => (
        <div key={i} className="missing">No-movement window T+{h.start} to T+{h.end}: {h.reason}</div>
      ))}
      {(scn.water_level ?? []).length > 0 && (
        <p className="muted small">River level forecast: {scn.water_level.map((p: [number, number]) => `T+${p[0]} ${p[1]} m`).join(" · ")}</p>
      )}
      <div className="grid3">
        <div className="card">
          <h3>Teams</h3>
          {scn.teams.map((t: Json) => <div key={t.id}>{t.name} <span className="muted">({t.skills.join(", ")}, {t.size} people)</span></div>)}
        </div>
        <div className="card">
          <h3>Stock at depot</h3>
          {scn.supplies.map((s: Json) => <div key={s.id}>{s.name}: <b>{s.stock}</b> {s.unit} <span className="muted">({s.kg_per_unit} kg each)</span></div>)}
        </div>
        <div className="card">
          <h3>Vehicles</h3>
          {scn.vehicles.map((v: Json) => <div key={v.id}>{v.name} <span className="muted">({v.vclass}, {v.capacity_kg} kg, {v.seats} seats)</span></div>)}
        </div>
      </div>

      <h3>Confirmed needs (planner input)</h3>
      <table>
        <thead><tr><th>ID</th><th>Zone</th><th>Need</th><th>Qty</th><th>Urgency</th><th>Deadline</th><th>Source</th><th /></tr></thead>
        <tbody>
          {d.needs.map((n: Json) => (
            <tr key={n.id}>
              <td>{n.id}</td><td>{zone(n.zone)}</td><td>{n.need_type}</td><td>{n.quantity} {n.unit}</td>
              <td><Status s={n.urgency} /></td><td>T+{n.deadline}</td>
              <td className="muted small">{n.source_claims.length ? `claim ${n.source_claims.join(", ")}` : "drill script"}</td>
              <td><button className="link" onClick={() => run("Removing need", () => api.removeNeed(d.id, n.id))}>remove</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      {!d.needs.length && <p className="muted">No confirmed needs yet. Confirm claims in Reports.</p>}

      <h3>Roads</h3>
      <table>
        <thead><tr><th>Route</th><th>Between</th><th>Minutes</th><th>Access</th><th>State</th><th /></tr></thead>
        <tbody>
          {scn.edges.map((e: Json) => {
            const closed = d.closed.includes(e.id);
            return (
              <tr key={e.id}>
                <td>{e.id} <span className="muted small">{e.name}</span></td><td>{e.a}–{e.b}</td><td>{e.minutes}</td>
                <td>{e.mode === "water" ? "boats only" : e.max_class === "small" ? "small vehicles only" : "road vehicles"}
                  {e.elevation_m != null && <span className="muted small"> · floods above {e.elevation_m} m</span>}</td>
                <td>{closed ? <Status s="closed" /> : <Status s="open" />}</td>
                <td><button className="link" onClick={() => run(closed ? "Opening road" : "Closing road", () => api.road(d.id, e.id, closed))}>
                  {closed ? "reopen" : "close"}</button></td>
              </tr>
            );
          })}
        </tbody>
      </table>

      <h3>Drill clock</h3>
      <div className="row">
        <span>Now T+{d.clock}. Advance to</span>
        <input type="number" value={to} min={d.clock} onChange={(e) => setTo(Number(e.target.value))} style={{ width: 90 }} />
        <button onClick={() => run("Advancing clock", () => api.advance(d.id, to))}>Advance</button>
      </div>
      {st.upcoming_events.length > 0 && (
        <p className="muted small">Scheduled in this drill: {st.upcoming_events.map((e: Json) =>
          `T+${e.at} ${e.kind === "new_need" ? "an incoming report" : `route ${e.edge_id} ${e.kind === "close_route" ? "closes" : "opens"}`}`).join("; ")}.
          After a change, generate a new plan: departed trips are kept.</p>
      )}
      {d.event_log.length > 0 && (
        <ul className="events">{d.event_log.map((e: Json, i: number) => (
          <li key={i}>T+{e.t}: {e.type.replace("_", " ")} {e.edge ?? ""} {e.note ? `– ${e.note}` : ""}</li>
        ))}</ul>
      )}
      <AuthorDrill ctx={ctx} />
    </div>
  );
}

function AuthorDrill({ ctx }: { ctx: Ctx }) {
  const { meta, load } = ctx;
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [rec, setRec] = useState<Json>(null);
  const [json, setJson] = useState("");
  const [err, setErr] = useState<string | null>(null);
  return (
    <div className="card draft">
      <h3>Describe a new drill (Agnes drafts it, you create it)</h3>
      <p className="muted small">Agnes fills a fixed schema on one of the three built-in networks: resources, stock, needs, road
        closures and a landfall window. Every value is range-checked; each need must quote your text. You review and edit the
        draft before anything is created.</p>
      <textarea rows={4} value={text} onChange={(e) => setText(e.target.value)}
        placeholder="e.g. Flood exercise: 3 rescue crews, 2 boats, one truck. Rooftop rescue in Kaveri Nagar within 90 minutes; the riverside village needs 600 litres of water by noon…" />
      <div className="row">
        <button disabled={busy || !meta.agnes_configured || text.trim().length < 20} onClick={async () => {
          setBusy(true); setErr(null);
          try { const r = await api.author(text); setRec(r); setJson(r.draft ? JSON.stringify(r.draft, null, 2) : ""); }
          catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
        }}>{busy ? "Agnes is drafting…" : "Draft with Agnes"}</button>
        {!meta.agnes_configured && <span className="muted small">Agnes not configured: start from a built-in drill instead.</span>}
      </div>
      {err && <div className="missing">{err}</div>}
      {rec?.error && <div className="missing">Agnes failed ({rec.error.kind}): {rec.error.detail}. {rec.error.fallback}.</div>}
      {rec && (
        <>
          {rec.issues.length > 0 && <ul className="issues">{rec.issues.map((i: string) =>
            <li key={i} className={i.startsWith("BLOCK") ? "block" : ""}>{i}</li>)}</ul>}
          <p className="muted small">Draft {rec.id} · {rec.model} · {rec.prompt_version}. Edit the JSON if needed:</p>
          <textarea rows={12} value={json} onChange={(e) => setJson(e.target.value)} spellCheck={false} />
          <div className="row">
            <button className="primary" disabled={!json} onClick={async () => {
              setErr(null);
              try { load(await api.createFromDraft(rec.id, JSON.parse(json))); setRec(null); setText(""); }
              catch (e) { setErr((e as Error).message); }
            }}>Create this drill</button>
            <button onClick={() => setRec(null)}>Discard</button>
          </div>
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Reports

function Highlight({ text, quote, found }: { text: string; quote?: string | null; found?: boolean | null }) {
  // Marks the quoted words inside the report (exact, case-insensitive match).
  const q = (quote ?? "").trim().replace(/^[ .,'"]+|[ .,'"]+$/g, "");
  const i = found && q ? text.toLowerCase().indexOf(q.toLowerCase()) : -1;
  if (i < 0) return <span>{text}</span>;
  return <span>{text.slice(0, i)}<mark>{text.slice(i, i + q.length)}</mark>{text.slice(i + q.length)}</span>;
}

function ClaimFields({ scenario, value, onChange }: { scenario: Json; value: Json; onChange: (v: Json) => void }) {
  const set = (k: string, v: unknown) => onChange({ ...value, [k]: v === "" ? null : v });
  return (
    <div className="fields">
      <label>Zone
        <select value={value.zone_id ?? ""} onChange={(e) => set("zone_id", e.target.value)}>
          <option value="">— missing —</option>
          {scenario.places.filter((p: Json) => p.kind === "zone").map((z: Json) => <option key={z.id} value={z.id}>{z.name}</option>)}
        </select></label>
      <label>Need
        <select value={value.need_type ?? ""} onChange={(e) => set("need_type", e.target.value)}>
          <option value="">— missing —</option>{NEED_TYPES.map((t) => <option key={t}>{t}</option>)}
        </select></label>
      <label>Quantity {value.need_type ? `(${UNIT[value.need_type]})` : ""}
        <input type="number" min={1} value={value.quantity ?? ""} onChange={(e) => set("quantity", e.target.value === "" ? null : Number(e.target.value))} /></label>
      <label>Urgency
        <select value={value.urgency ?? ""} onChange={(e) => set("urgency", e.target.value)}>
          <option value="">— missing —</option>{URGENCIES.map((t) => <option key={t}>{t}</option>)}
        </select></label>
      <label>Deadline T+ (optional)
        <input type="number" min={0} value={value.deadline ?? ""} onChange={(e) => set("deadline", e.target.value === "" ? null : Number(e.target.value))} /></label>
    </div>
  );
}

function ClaimCard({ ctx, claim, report }: { ctx: Ctx; claim: Json; report: Json }) {
  const { st, run } = ctx;
  const [f, setF] = useState<Json>(claim.fields);
  useEffect(() => setF(claim.fields), [claim]);
  const conflict = st.conflicts.find((k: Json) => k.status === "open" && k.claim_ids.includes(claim.id));
  const dirty = ["zone_id", "need_type", "quantity", "urgency", "deadline"].some((k) => (f[k] ?? null) !== (claim.fields[k] ?? null));
  const editable = claim.status === "needs_review";
  return (
    <div className={"claim " + claim.status}>
      <div className="claim-head">
        <b>{claim.id}</b>
        <span className={"src " + claim.source}>{claim.source === "agnes" ? `Agnes (${claim.model}, ${claim.prompt_version})` : claim.source === "rules" ? "rule-based draft" : "manual entry"}</span>
        <Status s={claim.status} />
        {claim.need_id && <span className="muted">→ need {claim.need_id}</span>}
      </div>
      <div className="evidence">
        {claim.quote ? (
          <>
            <span className={claim.quote_found ? "ok" : "bad"}>{claim.quote_found ? "✓ Quote found in report" : "✗ Quote NOT in report"}</span>
            <blockquote>“{claim.quote}”{claim.quote_english && <div className="muted small">{claim.quote_english}</div>}</blockquote>
          </>
        ) : <span className="muted small">No quote (officer entry)</span>}
        <div className="muted small">Report: <Highlight text={report?.text ?? ""} quote={claim.quote} found={claim.quote_found} /></div>
      </div>
      {claim.flags?.length > 0 && <ul className="flags">{claim.flags.map((x: string, i: number) => <li key={i}>{x}</li>)}</ul>}
      {claim.missing?.length > 0 && <div className="missing">Officer input needed: {claim.missing.join(", ")}</div>}
      {conflict && <div className="missing">In an open {conflict.kind}: resolve it below before confirming.</div>}
      {editable ? (
        <>
          <ClaimFields scenario={st.drill.scenario} value={f} onChange={setF} />
          <div className="row">
            <button disabled={!dirty} onClick={() => run("Saving edits", () => api.editClaim(claim.id, f))}>Save edits</button>
            <button className="primary" disabled={dirty}
              title={dirty ? "Save edits first" : ""}
              onClick={() => run("Confirming claim", () => api.confirm(claim.id))}>Confirm as need</button>
            <button className="danger" onClick={() => run("Rejecting claim", () => api.reject(claim.id))}>Reject</button>
          </div>
        </>
      ) : (
        <div className="muted small">{Object.entries(claim.fields).filter(([, v]) => v !== null).map(([k, v]) => `${k}: ${v}`).join(" · ")}</div>
      )}
    </div>
  );
}

function ManualEntry({ ctx, report, onDone }: { ctx: Ctx; report: Json; onDone: () => void }) {
  const [f, setF] = useState<Json>({});
  const [quote, setQuote] = useState("");
  return (
    <div className="card manual">
      <h4>Reviewed manual entry</h4>
      <ClaimFields scenario={ctx.st.drill.scenario} value={f} onChange={setF} />
      <label className="block">Supporting words from the report (optional)
        <input value={quote} onChange={(e) => setQuote(e.target.value)} placeholder="copy the exact words" /></label>
      <button onClick={async () => { await ctx.run("Adding manual claim", () => api.manualClaim(report.id, f, quote || undefined)); onDone(); }}>
        Add claim for review</button>
    </div>
  );
}

export function ReportsPanel({ ctx }: { ctx: Ctx }) {
  const { st, meta, run } = ctx;
  const d = st.drill;
  const [text, setText] = useState("");
  const [source, setSource] = useState("");
  const [manualFor, setManualFor] = useState<string | null>(null);
  const reports: Json[] = [...st.reports].reverse();
  const claimsBy = (rid: string) => st.claims.filter((c: Json) => c.report_id === rid);
  const claimById = (id: string) => st.claims.find((c: Json) => c.id === id);

  return (
    <div>
      <h2>Field reports</h2>
      <p className="muted">Agnes proposes claims with the exact supporting words. Nothing reaches the planner until you confirm it.</p>
      <div className="card">
        <div className="row">
          <select value="" onChange={(e) => {
            const r = meta.demo_reports.find((x: Json) => x.id === e.target.value);
            if (r) { setText(r.text); setSource(r.source); }
          }}>
            <option value="">Load a sample report…</option>
            {meta.demo_reports.filter((r: Json) => (r.drill ?? "earthquake") === (st.drill.hazard ?? "earthquake"))
              .map((r: Json) => <option key={r.id} value={r.id}>{r.label}</option>)}
          </select>
          <input placeholder="Source (e.g. phone call)" value={source} onChange={(e) => setSource(e.target.value)} />
        </div>
        <textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} placeholder="Paste a report in Kannada, Hindi or English" />
        <div className="row">
          <button className="primary" disabled={!text.trim()} onClick={async () => {
            const r = (await run("Saving report", () => api.addReport(d.id, text, source))) as Json;
            if (r) { setText(""); await run("Agnes extracting", () => api.extract(r.id, "agnes")); }
          }}>Add report and extract with Agnes</button>
          <button onClick={() => run("Checking duplicates and conflicts", () => api.reconcile(d.id, true))}>Check duplicates / conflicts</button>
        </div>
      </div>

      {st.conflicts.length > 0 && <h3>Duplicates and conflicts</h3>}
      {st.conflicts.map((k: Json) => (
        <div key={k.id} className={"card conflict " + k.status}>
          <div><Status s={k.kind} /> <Status s={k.status} /> <span className="muted small">({k.source})</span> {k.reason}</div>
          <div className="pair">
            {k.claim_ids.map((cid: string) => {
              const c = claimById(cid);
              return <div key={cid}><b>{cid}</b>: “{c?.quote}” <span className="muted small">{c && Object.entries(c.fields).filter(([kk, v]) => v !== null && ["zone_id", "need_type", "quantity", "people_affected", "urgency"].includes(kk)).map(([kk, v]) => `${kk}=${v}`).join(", ")}</span>
                {k.status === "open" && <button className="link" onClick={() => run("Resolving", () => api.resolve(k.id, "keep_one", cid))}>keep this one</button>}
              </div>;
            })}
          </div>
          {k.status === "open" ? (
            <div className="row">
              <button onClick={() => run("Resolving", () => api.resolve(k.id, "both_valid"))}>Both are separate incidents</button>
              <button className="danger" onClick={() => run("Resolving", () => api.resolve(k.id, "reject_all"))}>Reject both</button>
            </div>
          ) : <div className="muted small">Resolved: {k.resolution?.action}{k.resolution?.keep ? ` (kept ${k.resolution.keep})` : ""}</div>}
        </div>
      ))}

      {reports.map((r) => (
        <div key={r.id} className="report">
          <div className="report-head">
            <b>{r.id}</b> <span className="muted">T+{r.received_at} · {r.source || "no source"}</span>
            <span className="spacer" />
            <button className="link" onClick={() => run("Agnes extracting", () => api.extract(r.id, "agnes"))}>extract with Agnes</button>
            <button className="link" onClick={() => run("Rule draft", () => api.extract(r.id, "rules"))}>rule-based draft</button>
            <button className="link" onClick={() => setManualFor(manualFor === r.id ? null : r.id)}>manual entry</button>
          </div>
          <p className="report-text">{r.text}</p>
          {r.extraction?.status === "error" && (
            <div className="error-box">
              Agnes failed ({r.extraction.kind}): {r.extraction.error}. {r.extraction.fallback}.
              <button className="link" onClick={() => setManualFor(r.id)}>Open manual entry</button>
            </div>
          )}
          {r.extraction?.note && <div className="muted small">{r.extraction.note}</div>}
          {manualFor === r.id && <ManualEntry ctx={ctx} report={r} onDone={() => setManualFor(null)} />}
          {claimsBy(r.id).map((c: Json) => <ClaimCard key={c.id} ctx={ctx} claim={c} report={r} />)}
        </div>
      ))}
      {!reports.length && <p className="muted">No reports yet. Load a sample above.</p>}
    </div>
  );
}

// ------------------------------------------------------------------ Plan

function counts(outcomes: Json[]) {
  const c: Record<string, number> = { covered: 0, late: 0, partial: 0, unmet: 0 };
  for (const o of outcomes) c[o.status]++;
  return c;
}

function PlanTable({ ctx, rec }: { ctx: Ctx; rec: Json }) {
  const scn = ctx.st.drill.scenario;
  const team = (id: string) => scn.teams.find((t: Json) => t.id === id)?.name ?? id;
  const p = rec.plan;
  return (
    <div>
      <div className="row">
        <b>{p.policy === "mavryx" ? "MAVRYX (CP-SAT)" : p.policy === "urgency_first" ? "Urgency-first baseline" : "Officer edit"}</b>
        <Status s={rec.status} />
        <span className="muted small">{rec.id} · made at T+{rec.clock} · {p.solver_status} {p.solve_ms ? `${p.solve_ms} ms` : ""}</span>
      </div>
      <div className={"check " + (rec.check.ok ? "ok" : "bad")}>
        {rec.check.ok ? "✓ Checker: no violations (skills, stock, capacity, seats, routes, timing, double-booking)" :
          <>✗ Checker found {rec.check.violations.length} violation(s): cannot be approved
            <ul>{rec.check.violations.map((v: Json, i: number) => <li key={i}><code>{v.code}</code> {v.message}</li>)}</ul></>}
        {rec.check.warnings.map((w: string, i: number) => <div key={i} className="muted small">⚠ {w}</div>)}
      </div>
      {p.notes.map((n: string, i: number) => <div key={i} className="muted small">{n}</div>)}
      <table>
        <thead><tr><th>Need</th><th>Zone</th><th>Type</th><th>Asked</th><th>Planned (on time)</th><th>First arrival</th><th>Deadline</th><th>Status</th></tr></thead>
        <tbody>{p.outcomes.map((o: Json) => (
          <Fragment key={o.need_id}>
            <tr><td>{o.need_id}</td><td>{o.zone}</td><td>{o.need_type}</td><td>{o.requested}</td><td>{o.planned} ({o.planned_on_time})</td>
              <td>{o.first_arrival === null ? "—" : `T+${o.first_arrival}`}</td><td>T+{o.deadline}</td><td><Status s={o.status} /></td></tr>
            {o.reason && <tr className="reason"><td /><td colSpan={7}>{o.reason}</td></tr>}
          </Fragment>
        ))}</tbody>
      </table>
      <table>
        <thead><tr><th>Trip</th><th>Vehicle</th><th>To</th><th>Depart</th><th>Arrive</th><th>Back</th><th>Teams</th><th>Cargo</th></tr></thead>
        <tbody>{p.trips.map((t: Json) => (
          <tr key={t.id} className={t.frozen ? "frozen" : ""}>
            <td className="small">{t.id}{t.frozen ? " (departed)" : ""}</td><td>{t.vehicle_id}</td><td>{t.zone}</td>
            <td>T+{t.depart}</td><td>T+{t.arrive}</td><td>T+{t.return_at}</td>
            <td className="small">{t.team_ids.map(team).join(", ")}</td>
            <td className="small">{Object.entries(t.cargo).map(([k, v]) => `${v} ${k.replace("_", " ")}`).join(", ")}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

function PlanEditor({ ctx, rec, onDone }: { ctx: Ctx; rec: Json; onDone: () => void }) {
  const scn = ctx.st.drill.scenario;
  const needs: Json[] = rec.needs;
  const [trips, setTrips] = useState<Json[]>(rec.plan.trips.filter((t: Json) => !t.frozen).map((t: Json) => structuredClone(t)));
  const [note, setNote] = useState("");
  const upd = (i: number, k: string, v: unknown) => setTrips(trips.map((t, j) => (j === i ? { ...t, [k]: v } : t)));
  const updA = (i: number, ai: number, k: string, v: unknown) =>
    setTrips(trips.map((t, j) => (j === i ? { ...t, allocations: t.allocations.map((a: Json, b: number) => (b === ai ? { ...a, [k]: v } : a)) } : t)));
  return (
    <div className="card editor">
      <h4>Edit plan (times and routes are recomputed; the checker judges the result)</h4>
      {trips.map((t, i) => (
        <div key={i} className="edit-trip">
          <select value={t.vehicle_id} onChange={(e) => upd(i, "vehicle_id", e.target.value)}>
            {scn.vehicles.map((v: Json) => <option key={v.id}>{v.id}</option>)}</select>
          <select value={t.zone} onChange={(e) => upd(i, "zone", e.target.value)}>
            {scn.places.filter((p: Json) => p.kind === "zone").map((z: Json) => <option key={z.id}>{z.id}</option>)}</select>
          <label>depart T+<input type="number" value={t.depart} onChange={(e) => upd(i, "depart", Number(e.target.value))} style={{ width: 70 }} /></label>
          {t.allocations.map((a: Json, ai: number) => (
            <span key={ai} className="alloc">
              <select value={a.need_id} onChange={(e) => updA(i, ai, "need_id", e.target.value)}>
                {needs.map((n) => <option key={n.id} value={n.id}>{n.id} {n.need_type}</option>)}</select>
              {a.team_ids.length ? (
                <input value={a.team_ids.join(",")} title="team IDs, comma separated" style={{ width: 80 }}
                  onChange={(e) => { const ids = e.target.value.split(",").map((s) => s.trim()).filter(Boolean); updA(i, ai, "team_ids", ids); updA(i, ai, "quantity", ids.length); }} />
              ) : (
                <input type="number" value={a.quantity} style={{ width: 70 }} onChange={(e) => updA(i, ai, "quantity", Number(e.target.value))} />
              )}
            </span>
          ))}
          <button className="link danger" onClick={() => setTrips(trips.filter((_, j) => j !== i))}>remove trip</button>
        </div>
      ))}
      <div className="row">
        <button onClick={() => setTrips([...trips, { vehicle_id: scn.vehicles[0].id, zone: needs[0]?.zone ?? "A", depart: ctx.st.drill.clock, allocations: needs[0] ? [{ need_id: needs[0].id, team_ids: [], quantity: 1 }] : [] }])}>
          Add supply trip</button>
        <input placeholder="Reason for the edit" value={note} onChange={(e) => setNote(e.target.value)} />
        <button className="primary" onClick={async () => {
          const out = (await ctx.run("Checking edited plan", () => api.editPlan(rec.id, trips, note))) as Json;
          if (out) { ctx.setSelectedPlan(out.id); onDone(); }
        }}>Check edited plan</button>
        <button onClick={onDone}>Cancel</button>
      </div>
    </div>
  );
}

export function PlanPanel({ ctx }: { ctx: Ctx }) {
  const { st, run, selectedPlan, setSelectedPlan } = ctx;
  const d = st.drill;
  const [editing, setEditing] = useState(false);
  const [note, setNote] = useState("");
  const [reserveVehicle, setReserveVehicle] = useState("");
  const [reserveUntil, setReserveUntil] = useState<number>(d.clock + 240);
  const plans: Json[] = st.plans;
  const latest = [...plans].reverse().find((p) => p.plan.policy === "mavryx");
  const current = plans.find((p) => p.id === selectedPlan) ?? latest;
  const pair = current && plans.find((p) => p.id === current.pair_id);
  const stale = current && current.clock !== d.clock;

  return (
    <div>
      <h2>Plan</h2>
      <div className="row">
        <button className="primary" disabled={!d.needs.length} onClick={async () => {
          const reserve = reserveVehicle ? { reserve_vehicle: reserveVehicle, reserve_until: reserveUntil } : undefined;
          const out = (await run("Planning with CP-SAT and the baseline", () => api.plans(d.id, reserve))) as Json;
          if (out) setSelectedPlan(out.mavryx.id);
        }}>{plans.length ? "Replan now (T+" + d.clock + ")" : "Generate plan"}</button>
        {plans.length > 0 && (
          <select value={current?.id ?? ""} onChange={(e) => setSelectedPlan(e.target.value)}>
            {[...plans].reverse().map((p) => <option key={p.id} value={p.id}>{p.id} · {p.plan.policy} · T+{p.clock} · {p.status}</option>)}
          </select>
        )}
      </div>
      <div className="row small">
        <label title="Hold a vehicle back for critical requests only, e.g. keep one boat free for rooftop rescues">
          Hold in reserve{" "}
          <select value={reserveVehicle} onChange={(e) => setReserveVehicle(e.target.value)}>
            <option value="">no reserve</option>
            {d.scenario.vehicles.map((v: Json) => <option key={v.id} value={v.id}>{v.name}</option>)}
          </select>
        </label>
        {reserveVehicle && <label> critical-only until T+
          <input type="number" value={reserveUntil} min={d.clock + 1} onChange={(e) => setReserveUntil(Number(e.target.value))} style={{ width: 70 }} />
        </label>}
        {reserveVehicle && <span className="muted">The benchmark found no average gain from a fixed reserve; use it as a what-if.</span>}
      </div>
      {!plans.length && <p className="muted">Confirm needs first, then generate. MAVRYX and the urgency-first baseline plan from the same inputs.</p>}
      {current && (
        <>
          {stale && <div className="missing">This plan was made at T+{current.clock}; the clock is T+{d.clock}. Replan before approving.</div>}
          {pair && (
            <div className="compare">
              <h3>Comparison on the same inputs</h3>
              <table>
                <thead><tr><th /><th>Covered on time</th><th>Late</th><th>Partial</th><th>Unmet</th><th>Critical help: mean first arrival</th></tr></thead>
                <tbody>
                  {[current, pair].map((r) => {
                    const c = counts(r.plan.outcomes);
                    const crit = r.plan.outcomes.filter((o: Json) => o.urgency === "critical" && o.first_arrival !== null);
                    const mean = crit.length ? Math.round(crit.reduce((s: number, o: Json) => s + o.first_arrival, 0) / crit.length) : null;
                    return <tr key={r.id}><td><b>{r.plan.policy}</b></td><td>{c.covered}</td><td>{c.late}</td><td>{c.partial}</td><td>{c.unmet}</td>
                      <td>{mean === null ? "—" : `T+${mean}`}{crit.length < r.plan.outcomes.filter((o: Json) => o.urgency === "critical").length ? " (some unreached)" : ""}</td></tr>;
                  })}
                </tbody>
              </table>
              <p className="muted small">Planned outcomes. Use Replay for the simulated result under the drill's events and travel-time noise.</p>
            </div>
          )}
          <PlanTable ctx={ctx} rec={current} />
          {pair && <details><summary>Show the {pair.plan.policy} plan</summary><PlanTable ctx={ctx} rec={pair} /></details>}
          {current.status === "draft" && !editing && (
            <div className="decision card">
              <h4>Officer decision</h4>
              <input placeholder="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
              <div className="row">
                <button onClick={() => setEditing(true)}>Edit plan</button>
                <button className="primary" disabled={!current.check.ok || stale}
                  onClick={() => run("Approving for simulation", () => api.decide(current.id, "approve", note))}>Approve for simulation</button>
                <button className="danger" onClick={() => run("Rejecting", () => api.decide(current.id, "reject", note))}>Reject</button>
              </div>
            </div>
          )}
          {editing && <PlanEditor ctx={ctx} rec={current} onDone={() => setEditing(false)} />}
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Replay

function MetricsTable({ runs }: { runs: Json }) {
  const rows: [string, string][] = [
    ["fulfilled_on_time", "Requests met on time"], ["unserved_requests", "Requests that got nothing"],
    ["mean_wait_critical_min", "Mean wait, critical (min)"], ["critical_unserved", "Critical never reached"],
    ["unmet_food_kits", "Unmet food (kits)"], ["unmet_water_litres", "Unmet water (litres)"], ["blocked_trips", "Trips blocked"],
  ];
  const labels = Object.keys(runs);
  return (
    <table>
      <thead><tr><th /> {labels.map((l) => <th key={l}>{l === "approved" ? "Approved plan" : "Comparison"} ({runs[l].policy})</th>)}</tr></thead>
      <tbody>{rows.map(([k, label]) => (
        <tr key={k}><td>{label}</td>{labels.map((l) => <td key={l}>{runs[l].metrics[k] ?? "—"}</td>)}</tr>
      ))}</tbody>
    </table>
  );
}

export function ReplayPanel({ ctx }: { ctx: Ctx }) {
  const { st, run } = ctx;
  const d = st.drill;
  const [seed, setSeed] = useState(7);
  const sims: Json[] = st.sims;
  const sim = sims[sims.length - 1];
  return (
    <div>
      <h2>Replay in the simulator</h2>
      <p className="muted">The simulator is written separately from the planner. It replays the approved plan edge by edge with
        travel-time noise and the drill's road events (rerouting when a road closes ahead), and replays the baseline plan made
        at the same time under identical conditions.</p>
      <div className="row">
        <label>Seed <input type="number" value={seed} onChange={(e) => setSeed(Number(e.target.value))} style={{ width: 70 }} /></label>
        <button className="primary" disabled={!d.approved_plan_id} onClick={() => run("Simulating", () => api.simulate(d.id, seed))}>
          Simulate approved plan</button>
        {!d.approved_plan_id && <span className="muted">Approve a plan first.</span>}
        <a className="button" href={`/api/drills/${d.id}/export`}>Export replay data (JSON)</a>
      </div>
      {sim && (
        <>
          <h3>{sim.id} · seed {sim.seed} · noise σ={sim.noise_sigma}</h3>
          <MetricsTable runs={sim.runs} />
          <div className="card">
            <h4>Plain-language explanation</h4>
            {!sim.explanation && <button onClick={() => run("Agnes drafting explanation", () => api.explain(sim.id))}>Draft with Agnes</button>}
            {sim.explanation && (sim.explanation.verified ? (
              <><div className="ok">✓ Every number checked against the saved results ({sim.explanation.model}, {sim.explanation.prompt_version})</div>
                <p>{sim.explanation.shown}</p></>
            ) : (
              <><div className="bad">Explanation withheld: {sim.explanation.problems.join("; ")}</div>
                <p className="muted small">Raw numbers are shown in the table above.</p>
                {sim.explanation.text && <details><summary>Unverified draft</summary><p className="muted">{sim.explanation.text}</p></details>}</>
            ))}
          </div>
          <h3>Timeline (approved plan)</h3>
          <ul className="timeline">
            {sim.runs.approved.log.map((e: Json, i: number) => (
              <li key={i} className={e.type}><b>T+{e.t}</b> {e.type} {e.vehicle ?? ""} {e.zone ? `→ ${e.zone}` : ""} {e.detail ?? ""}
                {e.teams?.length ? ` teams ${e.teams.join(", ")}` : ""} {e.cargo && Object.keys(e.cargo).length ? ` cargo ${JSON.stringify(e.cargo)}` : ""}</li>
            ))}
          </ul>
          <h3>Per request (approved plan)</h3>
          <table>
            <thead><tr><th>Need</th><th>Type</th><th>Delivered</th><th>First arrival</th><th>Deadline</th><th>Status</th></tr></thead>
            <tbody>{sim.runs.approved.metrics.per_need.map((p: Json) => (
              <tr key={p.need_id}><td>{p.need_id}</td><td>{p.need_type}</td><td>{p.delivered}/{p.requested}</td>
                <td>{p.first_arrival === null ? "—" : `T+${p.first_arrival}`}</td><td>T+{p.deadline}</td><td><Status s={p.status} /></td></tr>
            ))}</tbody>
          </table>
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Evidence

export function EvidencePanel({ ctx }: { ctx: Ctx }) {
  const { st } = ctx;
  const [bench, setBench] = useState<Json>(null);
  useEffect(() => { api.benchmark().then(setBench).catch(() => setBench(null)); }, []);
  const calls: Json[] = st.agnes_calls;
  const totals = useMemo(() => ({
    n: calls.length, failed: calls.filter((c) => c.status !== "ok").length, retries: calls.reduce((s, c) => s + (c.retries || 0), 0),
    tokens: calls.reduce((s, c) => s + (c.tokens_in || 0) + (c.tokens_out || 0), 0),
    cost: calls.some((c) => c.cost_usd !== null) ? calls.reduce((s, c) => s + (c.cost_usd || 0), 0) : null,
  }), [calls]);
  return (
    <div>
      <h2>Evidence and audit</h2>
      <h3>Agnes calls in this drill</h3>
      <p className="muted small">{totals.n} calls · {totals.failed} failed · {totals.retries} retries · {totals.tokens} tokens · cost {totals.cost === null ? "not configured" : `$${totals.cost.toFixed(5)}`}</p>
      <table>
        <thead><tr><th>Task</th><th>Prompt</th><th>Model (requested → returned)</th><th>Status</th><th>HTTP</th><th>Retries</th><th>Latency</th><th>Tokens</th><th>Fault</th></tr></thead>
        <tbody>{calls.map((c) => (
          <tr key={c.seq}><td>{c.task}</td><td>{c.prompt_version}</td><td className="small">{c.model_requested} → {c.model_returned ?? "—"}</td>
            <td><Status s={c.status} />{c.error && <div className="small muted">{c.error}</div>}</td><td>{c.http_status ?? "—"}</td><td>{c.retries}</td>
            <td>{Math.round(c.latency_ms)} ms</td><td>{c.tokens_in ?? "—"}/{c.tokens_out ?? "—"}</td><td>{c.fault}</td></tr>
        ))}</tbody>
      </table>
      <h3>Decision log</h3>
      <table>
        <thead><tr><th>#</th><th>Action</th><th>Subject</th><th>By</th><th>Note</th></tr></thead>
        <tbody>{st.decisions.map((x: Json) => (
          <tr key={x.seq}><td>{x.seq}</td><td>{x.action}</td><td className="small">{x.subject_id}</td><td>{x.actor}</td><td className="small">{x.note}</td></tr>
        ))}</tbody>
      </table>
      <h3>Benchmark (held-out synthetic scenarios)</h3>
      {!bench?.available ? <p className="muted">Not run yet: <code>make benchmark</code></p> : (
        <>
          <p className="muted small">{bench.planning.rows.length} paired runs, generated {bench.generated_at}. Simulation results, not field results.</p>
          <table>
            <thead><tr><th>Metric</th><th>MAVRYX</th><th>Urgency-first</th><th>Diff [95% CI]</th><th>Better/worse/tie</th></tr></thead>
            <tbody>{Object.entries(bench.planning.summary).map(([k, s]: [string, Json]) => (
              <tr key={k}><td className="small">{s.label}</td><td>{s.mavryx_mean}</td><td>{s.baseline_mean}</td>
                <td>{s.mean_diff} [{s.ci95[0]}, {s.ci95[1]}]</td><td>{s.mavryx_better}/{s.mavryx_worse}/{s.ties}</td></tr>
            ))}</tbody>
          </table>
          <p className="muted small">Checker caught {bench.checker.caught}/{bench.checker.injected} deliberately broken plans.
            Replanning median {bench.planning.replan_ms.mavryx_median} ms (p95 {bench.planning.replan_ms.mavryx_p95} ms).
            Extraction micro-F1 on {bench.extraction.reports} labelled reports: rule baseline {bench.extraction.rules_baseline.micro_f1}
            {(bench.extraction.agnes_runs ?? []).length
              ? (bench.extraction.agnes_runs as Json[]).map((r) => `; ${r.model_requested} ${r.micro_f1} (${r.failed_reports.length} failed, median ${Math.round(r.latency_ms_median)} ms)`).join("")
              : "; Agnes not scored in this run"}.</p>
          {bench.hazards && Object.entries(bench.hazards).map(([hz, h]: [string, Json]) => (
            <Fragment key={hz}>
              <h3>{hz === "flood" ? "Flood" : "Cyclone"} ({h.family}, {h.runs} paired runs)</h3>
              <table>
                <thead><tr><th>Metric</th><th>MAVRYX</th><th>Urgency-first</th><th>Diff [95% CI]</th><th>Better/worse/tie</th></tr></thead>
                <tbody>{Object.entries(h.mavryx_vs_urgency_first).map(([k, s]: [string, Json]) => (
                  <tr key={k}><td className="small">{s.label}</td><td>{s.a_mean}</td><td>{s.b_mean}</td>
                    <td>{s.mean_diff} [{s.ci95[0]}, {s.ci95[1]}]</td><td>{s.a_better}/{s.a_worse}/{s.ties}</td></tr>
                ))}</tbody>
              </table>
              {h.reserve_vs_mavryx && <p className="muted small">Boat reserve (critical-only until T+{h.reserve_until}) vs none:{" "}
                {Object.values(h.reserve_vs_mavryx).map((s: Json) => `${s.label}: ${s.mean_diff} [${s.ci95[0]}, ${s.ci95[1]}]`).join("; ")}.</p>}
            </Fragment>
          ))}
          {bench.extraction.impact && (
            <>
              <h3>What extraction errors cost the plan ({bench.extraction.impact.reports} held-out reports)</h3>
              <table>
                <thead><tr><th>Needs from</th><th>Labelled needs met</th><th>Critical met</th><th>No credit (wrong/late)</th></tr></thead>
                <tbody>{Object.entries(bench.extraction.impact.results).map(([k, t]: [string, Json]) => (
                  <tr key={k}><td>{k}</td><td>{t.gold_needs_met}/{t.gold_needs}</td><td>{t.critical_met}/{t.critical_needs}</td><td>{t.uncredited_needs}</td></tr>
                ))}</tbody>
              </table>
            </>
          )}
        </>
      )}
    </div>
  );
}
