import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import type { Json } from "./api";

// Synthetic drill map on a plain grid (no map tiles: works offline, makes no claim about real geography).
const STATUS_COLOR: Record<string, string> = {
  covered: "#1b9e5a", late: "#d98c00", partial: "#d98c00", unmet: "#c62828", none: "#5c6b7a",
};
const VEHICLE_COLOR = ["#2b59c3", "#8e44ad", "#00897b", "#e64a19"];

const WATER = "#1e88e5";

export function MapView({ scenario, closed, clock, outcomes, trips }: {
  scenario: Json; closed: string[]; clock: number; outcomes: Json[] | null; trips: Json[] | null;
}) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const layer = useRef<L.LayerGroup | null>(null);

  useEffect(() => {
    if (!el.current || map.current) return;
    map.current = L.map(el.current, { crs: L.CRS.Simple, minZoom: -1, maxZoom: 2, zoomSnap: 0.25, attributionControl: false });
    map.current.fitBounds([[0, 40], [600, 560]]);
    layer.current = L.layerGroup().addTo(map.current);
    return () => { map.current?.remove(); map.current = null; };
  }, []);

  useEffect(() => {
    const g = layer.current;
    if (!g) return;
    g.clearLayers();
    const pos: Record<string, [number, number]> = {};
    for (const p of scenario.places) pos[p.id] = [p.y, p.x];
    for (const e of scenario.edges) {
      const isClosed = closed.includes(e.id);
      const water = e.mode === "water";
      // a waterway is drawn slightly offset so it stays visible next to the road it replaces
      const off = water ? 7 : 0;
      const ends: [number, number][] = [[pos[e.a][0] + off, pos[e.a][1] + off], [pos[e.b][0] + off, pos[e.b][1] + off]];
      if (water && isClosed) {
        L.polyline(ends, { color: WATER, weight: 2, dashArray: "2 6", opacity: 0.45 })
          .bindTooltip(`${e.id} ${e.name || ""}: not navigable yet (opens if the road floods)`).addTo(g);
        continue;
      }
      L.polyline(ends, {
        color: water ? WATER : isClosed ? "#c62828" : e.max_class === "small" ? "#e08a00" : "#7a8794",
        weight: isClosed ? 4 : 5, dashArray: isClosed ? "8 8" : e.max_class === "small" ? "2 8" : undefined, opacity: 0.85,
      }).bindTooltip(`${e.id} ${e.name || ""}: ${e.minutes} min${water ? ", boats only" : e.max_class === "small" ? ", small vehicles only" : ""}`
        + `${e.elevation_m != null ? `, road level ${e.elevation_m} m` : ""}${isClosed ? (e.floods_to ? " (FLOODED)" : " (CLOSED)") : ""}`)
        .addTo(g);
    }
    const vehicles: string[] = scenario.vehicles.map((v: Json) => v.id);
    (trips || []).forEach((t: Json) => {
      const pts = (t.path || []).map((n: string) => pos[n]).filter(Boolean);
      const off = vehicles.indexOf(t.vehicle_id) * 5 - 4;
      if (pts.length > 1)
        L.polyline(pts.map(([y, x]: [number, number]) => [y + off, x + off]), {
          color: VEHICLE_COLOR[vehicles.indexOf(t.vehicle_id) % 4], weight: 3, opacity: t.frozen ? 0.4 : 0.95,
        }).bindTooltip(`${t.vehicle_id} → ${t.zone}: depart T+${t.depart}, arrive T+${t.arrive}${t.frozen ? " (departed)" : ""}`)
          .addTo(g);
    });
    for (const p of scenario.places) {
      if (p.kind === "zone") {
        const os = (outcomes || []).filter((o: Json) => o.zone === p.id);
        const worst = os.find((o: Json) => o.status === "unmet") ? "unmet"
          : os.find((o: Json) => o.status !== "covered") ? "late" : os.length ? "covered" : "none";
        L.circleMarker(pos[p.id], { radius: 16, color: STATUS_COLOR[worst], fillOpacity: 0.35, weight: 3 })
          .bindTooltip(`${p.name}${os.length ? "<br>" + os.map((o: Json) => `${o.need_id} ${o.need_type}: ${o.status}`).join("<br>") : ""}`)
          .addTo(g);
        L.marker(pos[p.id], { icon: L.divIcon({ className: "map-label", html: p.id, iconSize: [20, 20] }) }).addTo(g);
      } else if (p.kind === "depot") {
        L.rectangle([[p.y - 12, p.x - 12], [p.y + 12, p.x + 12]], { color: "#1d2733", fillOpacity: 0.8, weight: 1 })
          .bindTooltip(p.name).addTo(g);
      } else {
        L.circleMarker(pos[p.id], { radius: 4, color: "#1d2733", fillOpacity: 1 }).bindTooltip(p.name).addTo(g);
      }
    }
  }, [scenario, closed, outcomes, trips]);

  const halts: Json[] = scenario.halts ?? [];
  const activeHalt = halts.find((h) => h.start <= clock && clock < h.end);
  const level = [...(scenario.water_level ?? [])].reverse().find((p: [number, number]) => p[0] <= clock);
  return (
    <div className="map-wrap">
      {(activeHalt || halts.length > 0 || level) && (
        <div className={"hazard-bar" + (activeHalt ? " active" : "")}>
          {activeHalt ? <>NO MOVEMENT until T+{activeHalt.end}: {activeHalt.reason}</>
            : halts.length ? <>No-movement window {halts.map((h) => `T+${h.start}–T+${h.end}`).join(", ")}</> : null}
          {level && <> River level {level[1]} m (T+{level[0]})</>}
        </div>
      )}
      <div ref={el} className="map" aria-label="Synthetic drill map" />
      <div className="legend">
        <span><i style={{ background: "#7a8794" }} /> road</span>
        <span><i style={{ background: "#e08a00" }} /> small vehicles only</span>
        <span><i style={{ background: "#c62828" }} /> closed</span>
        {scenario.edges.some((e: Json) => e.mode === "water") && <span><i style={{ background: WATER }} /> waterway (boats)</span>}
        <span><b style={{ color: STATUS_COLOR.covered }}>●</b> covered</span>
        <span><b style={{ color: STATUS_COLOR.late }}>●</b> late/partial</span>
        <span><b style={{ color: STATUS_COLOR.unmet }}>●</b> unmet</span>
      </div>
    </div>
  );
}
