"""Shortest paths over the road graph, respecting closures and vehicle class limits."""

from __future__ import annotations

import heapq
import math
from collections.abc import Iterable

from .models import Edge, Scenario, Vehicle
from .models import passable as class_ok

INF = math.inf


def passable(edge: Edge, vclass: str, closed: set[str] | None = None) -> bool:
    """`closed` is the authoritative set of closed edges; None means the T+0 state."""
    if (edge.id in closed) if closed is not None else not edge.open:
        return False
    return class_ok(edge, vclass)


def shortest_path(
    edges: Iterable[Edge], src: str, dst: str, vclass: str, closed: set[str] | None = None
) -> tuple[float, list[str]]:
    """Return (minutes, node path). (inf, []) when unreachable."""
    adj: dict[str, list[tuple[str, float]]] = {}
    for e in edges:
        if passable(e, vclass, closed):
            adj.setdefault(e.a, []).append((e.b, e.minutes))
            adj.setdefault(e.b, []).append((e.a, e.minutes))
    dist = {src: 0.0}
    prev: dict[str, str] = {}
    pq = [(0.0, src)]
    while pq:
        d, u = heapq.heappop(pq)
        if u == dst:
            break
        if d > dist.get(u, INF):
            continue
        for v, w in adj.get(u, []):
            nd = d + w
            if nd < dist.get(v, INF):
                dist[v] = nd
                prev[v] = u
                heapq.heappush(pq, (nd, v))
    if dst not in dist:
        return INF, []
    path = [dst]
    while path[-1] != src:
        path.append(prev[path[-1]])
    return dist[dst], path[::-1]


def travel_minutes(scn: Scenario, vehicle: Vehicle, zone: str, closed: set[str] | None = None) -> tuple[int | None, list[str]]:
    """One-way depot -> zone time for this vehicle, rounded up. None if unreachable."""
    d, path = shortest_path(scn.edges, scn.depot, zone, vehicle.vclass, closed)
    if d == INF:
        return None, []
    return int(math.ceil(d * vehicle.speed_factor)), path
