import { useCallback, useEffect, useMemo, useState } from "react";
import { api, type Json } from "./api";
import { MapView } from "./MapView";
import { DrillPanel, EvidencePanel, PlanPanel, ReplayPanel, ReportsPanel } from "./panels";

const TABS = ["Drill", "Reports", "Plan", "Replay", "Evidence"] as const;
type Tab = (typeof TABS)[number];

export type Ctx = {
  load: (state: Json) => void;
  st: Json;
  meta: Json;
  run: (label: string, fn: () => Promise<unknown>) => Promise<unknown>;
  refresh: () => Promise<void>;
  busy: string | null;
  selectedPlan: string | null;
  setSelectedPlan: (id: string | null) => void;
  go: (t: Tab) => void;
};

export function App() {
  const [meta, setMeta] = useState<Json>(null);
  const [st, setSt] = useState<Json>(null);
  const [tab, setTab] = useState<Tab>("Drill");
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ kind: "error" | "ok"; text: string } | null>(null);
  const [selectedPlan, setSelectedPlan] = useState<string | null>(null);
  const [hazard, setHazard] = useState<string>("earthquake");

  const drillId: string | null = st?.drill?.id ?? null;

  const refresh = useCallback(async () => {
    if (drillId) setSt(await api.drill(drillId));
  }, [drillId]);

  const run = useCallback(async (label: string, fn: () => Promise<unknown>) => {
    setBusy(label);
    setMsg(null);
    try {
      const out = await fn();
      if (drillId) setSt(await api.drill(drillId));
      return out;
    } catch (e) {
      setMsg({ kind: "error", text: (e as Error).message });
      if (drillId) setSt(await api.drill(drillId));
      return undefined;
    } finally {
      setBusy(null);
    }
  }, [drillId]);

  useEffect(() => {
    (async () => {
      setMeta(await api.meta());
      const ds = await api.drills();
      setSt(ds.length ? await api.drill(ds[0].id) : await api.newDrill({}));
    })().catch((e) => setMsg({ kind: "error", text: String(e) }));
  }, []);

  const plan = useMemo(() => {
    const plans: Json[] = st?.plans ?? [];
    return plans.find((p) => p.id === selectedPlan)
      ?? plans.find((p) => p.id === st?.drill?.approved_plan_id)
      ?? [...plans].reverse().find((p) => p.plan.policy === "mavryx");
  }, [st, selectedPlan]);

  if (!st || !meta) return <div className="loading">Loading MAVRYX…</div>;
  const load = (s: Json) => { setSt(s); setSelectedPlan(null); setTab("Drill"); };
  const ctx: Ctx = { st, meta, run, refresh, busy, selectedPlan, setSelectedPlan, go: setTab, load };
  const d = st.drill;
  const pendingClaims = st.claims.filter((c: Json) => c.status === "needs_review").length;
  const openConflicts = st.conflicts.filter((c: Json) => c.status === "open").length;

  return (
    <div className="app">
      <header>
        <div className="brand">
          <strong>MAVRYX</strong>
          <span className="sub">supervised drill · synthetic data · no real dispatch</span>
        </div>
        <div className="clock" title="Drill clock (minutes since T+0)">T+{d.clock} min</div>
        <div className="drill-picker">
          <span>{d.name}</span>
          <select value={hazard} onChange={(e) => setHazard(e.target.value)} aria-label="Hazard for a new drill">
            {(meta.hazards ?? ["earthquake"]).map((h: string) => <option key={h}>{h}</option>)}
          </select>
          <button onClick={async () => load(await api.newDrill({ scenario: hazard === "earthquake" ? "base" : hazard }))}>
            New drill
          </button>
        </div>
        <div className={"agnes " + (meta.agnes_configured ? "on" : "off")}
          title={`Agnes host ${meta.agnes_host}; prompts ${Object.values(meta.prompt_versions).join(", ")}`}>
          Agnes: {meta.agnes_configured ? meta.agnes_model : "not configured (manual entry available)"}
        </div>
        <label className="fault" title="Test injection: simulate Agnes failures to show the fallback">
          Fault injection
          <select value={meta.fault} onChange={async (e) => { await api.fault(e.target.value); setMeta(await api.meta()); }}>
            {meta.fault_modes.map((m: string) => <option key={m}>{m}</option>)}
          </select>
        </label>
      </header>
      {msg && <div className={"toast " + msg.kind} onClick={() => setMsg(null)}>{msg.text}</div>}
      {busy && <div className="busy">{busy}…</div>}
      <main>
        <section className="left">
          <MapView scenario={d.scenario} closed={d.closed} clock={d.clock} outcomes={plan?.plan.outcomes ?? null} trips={plan?.plan.trips ?? null} />
          <p className="map-caption">
            {plan ? <>Map shows <b>{plan.plan.policy}</b> plan {plan.id} ({plan.status}).</> : "No plan yet."}
          </p>
        </section>
        <section className="right">
          <nav>
            {TABS.map((t) => (
              <button key={t} className={t === tab ? "active" : ""} onClick={() => setTab(t)}>
                {t}
                {t === "Reports" && pendingClaims + openConflicts > 0 && <span className="badge">{pendingClaims + openConflicts}</span>}
              </button>
            ))}
          </nav>
          <div className="panel">
            {tab === "Drill" && <DrillPanel ctx={ctx} />}
            {tab === "Reports" && <ReportsPanel ctx={ctx} />}
            {tab === "Plan" && <PlanPanel ctx={ctx} />}
            {tab === "Replay" && <ReplayPanel ctx={ctx} />}
            {tab === "Evidence" && <EvidencePanel ctx={ctx} />}
          </div>
        </section>
      </main>
    </div>
  );
}
