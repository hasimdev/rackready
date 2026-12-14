"""Go-live dates. Plain arithmetic, no AI.

A pod can start installation when every part it needs is on site and every
facility gate it depends on is done. Supply at a site is handed out in pod order,
so pod 2 only counts units left over after the shared equipment and pod 1.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from .models import Cluster, State


@dataclass(frozen=True)
class Need:
    key: str          # part id or gate id
    name: str
    kind: str         # "part" or "facility"
    ready: date | None  # None: not enough supply is on order
    source: str


@dataclass(frozen=True)
class Pod:
    cluster: str
    number: int
    gpus: int
    target: date
    needs: tuple[Need, ...]     # latest first
    live: date | None

    @property
    def blocker(self) -> Need:
        return self.needs[0]

    @property
    def next_blocker(self) -> Need | None:
        return self.needs[1] if len(self.needs) > 1 else None

    @property
    def days_gained_by_fix(self) -> int | None:
        """Days won by fixing the blocker before the next one takes over."""
        a, b = self.blocker, self.next_blocker
        if b is None or a.ready is None or b.ready is None:
            return None
        return (a.ready - b.ready).days

    @property
    def days_late(self) -> int | None:
        return None if self.live is None else max(0, (self.live - self.target).days)


def demand_through(cluster: Cluster, part: str, pod: int) -> int:
    return cluster.shared.get(part, 0) + cluster.per_pod.get(part, 0) * pod


def _arrival_order(state: State, site: str, part: str, slips: dict[str, int]):
    rows = []
    for line in state.lines:
        if line.site == site and line.part == part:
            due = line.due + timedelta(days=slips.get(line.id, 0))
            rows.append((max(due, state.as_of), line.qty, line.id))
    return sorted(rows)


def schedule_cluster(state: State, cluster: Cluster, slips: dict[str, int] | None = None) -> list[Pod]:
    slips = slips or {}
    parts = list(dict.fromkeys([*cluster.shared, *cluster.per_pod]))
    supply = {p: _arrival_order(state, cluster.id, p, slips) for p in parts}
    pods = []
    for number, target in enumerate(cluster.pod_targets, start=1):
        needs = []
        for part in parts:
            want = demand_through(cluster, part, number)
            have = cluster.on_hand.get(part, 0)
            ready, source = (state.as_of, "On site") if have >= want else (None, "Not enough on order")
            if have < want:
                for due, qty, line_id in supply[part]:
                    have += qty
                    if have >= want:
                        ready, source = due, line_id
                        break
            needs.append(Need(part, state.parts[part].name, "part", ready, source))
        for gate in cluster.gates:
            if number in gate.pods:
                due = max(gate.due + timedelta(days=slips.get(gate.id, 0)), state.as_of)
                needs.append(Need(gate.id, gate.name, "facility", due, state.suppliers[gate.supplier].name))
        needs.sort(key=lambda n: (n.ready or date.max, n.key), reverse=True)
        first = needs[0].ready
        live = None if first is None else first + timedelta(days=state.install_days)
        pods.append(Pod(cluster.id, number, cluster.gpus_per_pod, target, tuple(needs), live))
    return pods


def schedule(state: State, slips: dict[str, int] | None = None) -> dict[str, list[Pod]]:
    return {cid: schedule_cluster(state, c, slips) for cid, c in state.clusters.items()}


def fully_covered(sched: dict[str, list[Pod]]) -> bool:
    return all(p.live is not None for pods in sched.values() for p in pods)


def pod_delay_cost(state: State, pod: Pod) -> float:
    """Value of the GPU hours lost between the target date and the go-live date."""
    return (pod.days_late or 0) * pod.gpus * 24 * state.gpu_hour_value


def delay_cost(state: State, sched: dict[str, list[Pod]]) -> float:
    return sum(pod_delay_cost(state, p) for pods in sched.values() for p in pods)
