"""Go-live dates. Plain arithmetic, no AI.

A pod can start installation when every part it needs is on site and every
milestone it depends on is done. Supply at a site is handed out in pod order, so
pod 2 only counts units left over after the shared equipment and pod 1.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from .models import Cluster, State


@dataclass(frozen=True)
class Need:
    """One thing a pod is waiting for, and the day it is ready."""
    key: str               # part id or milestone id
    name: str
    ready: date | None     # None: not enough is on order
    source: str
    overdue: bool = False  # the date has passed and it still isn't here


@dataclass(frozen=True)
class Pod:
    cluster: str
    number: int
    gpus: int
    target: date
    needs: tuple[Need, ...]               # latest first, missing supply before everything
    steps: tuple[tuple[str, date], ...]   # (install step, day it finishes)

    @property
    def ready(self) -> date | None:
        """The day installation can start."""
        return self.needs[0].ready

    @property
    def live(self) -> date | None:
        return self.steps[-1][1] if self.steps else None

    @property
    def days_late(self) -> int | None:
        return None if self.live is None else max(0, (self.live - self.target).days)

    @property
    def blockers(self) -> tuple[Need, ...]:
        """Everything that shares the latest date. Usually one item."""
        return tuple(n for n in self.needs if n.ready == self.ready)

    @property
    def next_blockers(self) -> tuple[Need, ...]:
        """What takes over once every current blocker is fixed."""
        rest = self.needs[len(self.blockers):]
        return tuple(n for n in rest if n.ready == rest[0].ready) if rest else ()

    @property
    def days_gained(self) -> int | None:
        """Days won by fixing the blockers before the next one takes over."""
        if self.ready is None or not self.next_blockers:
            return None
        return (self.ready - self.next_blockers[0].ready).days


def demand_through(cluster: Cluster, part: str, pod: int) -> int:
    """Units needed to finish the shared equipment and pods 1 to `pod`."""
    return cluster.shared.get(part, 0) + cluster.per_pod.get(part, 0) * pod


def _part_need(state: State, cluster: Cluster, part: str, pod: int) -> Need:
    name = state.parts[part].name
    want = demand_through(cluster, part, pod)
    have = cluster.on_hand.get(part, 0)
    if have >= want:
        return Need(part, name, state.as_of, "in stock")
    lines = sorted((l for l in state.lines if l.site == cluster.id and l.part == part),
                   key=lambda l: (l.due, l.id))
    for line in lines:
        have += line.qty
        if have >= want:
            return Need(part, name, max(line.due, state.as_of), line.po, line.due < state.as_of)
    return Need(part, name, None, f"{want - have:,} more needed on order")


def schedule_cluster(state: State, cluster: Cluster) -> list[Pod]:
    pods = []
    for number, target in enumerate(cluster.pod_targets, start=1):
        needs = [_part_need(state, cluster, part, number)
                 for part in dict.fromkeys([*cluster.shared, *cluster.per_pod])
                 if demand_through(cluster, part, number) > 0]
        for gate in cluster.gates:
            if number in gate.pods:
                ready = state.as_of if gate.done else max(gate.due, state.as_of)
                needs.append(Need(gate.id, gate.name, ready, state.suppliers[gate.supplier].name,
                                  overdue=not gate.done and gate.due < state.as_of))
        needs.sort(key=lambda n: n.name)
        needs.sort(key=lambda n: n.ready or date.max, reverse=True)
        steps, day = [], needs[0].ready
        if day is not None:
            for step in state.install_steps:
                day += timedelta(days=step.days)
                steps.append((step.name, day))
        pods.append(Pod(cluster.id, number, cluster.gpus_per_pod, target, tuple(needs), tuple(steps)))
    return pods


def schedule(state: State) -> dict[str, list[Pod]]:
    return {cid: schedule_cluster(state, c) for cid, c in state.clusters.items()}


def pods_without_a_date(sched: dict[str, list[Pod]]) -> list[Pod]:
    return [p for pods in sched.values() for p in pods if p.live is None]


def fully_covered(sched: dict[str, list[Pod]]) -> bool:
    return not pods_without_a_date(sched)


def pod_delay_cost(state: State, pod: Pod) -> float:
    """Value of the GPU hours lost between the target date and the go-live date."""
    if pod.days_late is None:
        raise ValueError(f"{pod.cluster} pod {pod.number} has no go-live date, so its cost is unknown")
    return pod.days_late * pod.gpus * 24 * state.gpu_hour_value


def delay_cost(state: State, sched: dict[str, list[Pod]]) -> float:
    """Total over the pods that have a date. Check pods_without_a_date() as well:
    those pods cost money too, but nobody can say how much yet."""
    return sum(pod_delay_cost(state, p) for pods in sched.values() for p in pods if p.live)


def delay_order(state: State, po: str, days: int) -> State:
    """What if this order slips? Returns a new state and leaves the original alone."""
    new = state.model_copy(deep=True)
    lines = [l for l in new.lines if l.po == po]
    if not lines:
        raise KeyError(f"There is no order {po}")
    for line in lines:
        line.due += timedelta(days=days)
    return new
