"""How likely is the date? Replays each supplier's own delivery record."""
from __future__ import annotations

import random
from collections import Counter

from .engine import schedule
from .models import State


def simulate(state: State, trials: int = 600, seed: int = 7) -> dict[str, dict]:
    """Draw a past slip for every open line and gate, then rebuild the schedule.

    Each line has its own random stream. Adding or moving one line leaves every
    other line's draws alone, so before and after plans can be compared fairly.
    """
    draws: dict[str, list[int]] = {}

    def add(key: str, supplier: str) -> None:
        rng = random.Random(f"{seed}:{key}")
        history = state.suppliers[supplier].slip_history or [0]
        draws[key] = [rng.choice(history) for _ in range(trials)]

    for line in state.lines:
        if not line.moved_by_us:
            add(line.id, line.supplier)
    for cluster in state.clusters.values():
        for gate in cluster.gates:
            add(gate.id, gate.supplier)

    last: dict[str, list] = {cid: [] for cid in state.clusters}
    on_time: Counter = Counter()
    blockers: dict[str, Counter] = {cid: Counter() for cid in state.clusters}
    uncovered: set[str] = set()
    for t in range(trials):
        slips = {k: v[t] for k, v in draws.items()}
        for cid, pods in schedule(state, slips).items():
            if any(p.live is None for p in pods):
                uncovered.add(cid)
                continue
            final = max(pods, key=lambda p: p.live)
            last[cid].append(final.live)
            blockers[cid][final.blocker.name] += 1
            on_time[cid] += all(p.live <= p.target for p in pods)

    out = {}
    for cid, dates in last.items():
        if cid in uncovered:
            out[cid] = {"p50": None, "p80": None, "on_time": 0.0, "blockers": []}
            continue
        dates.sort()
        pick = lambda q: dates[min(len(dates) - 1, int(q * len(dates)))]
        out[cid] = {
            "p50": pick(0.5), "p80": pick(0.8), "on_time": on_time[cid] / trials,
            "blockers": [{"name": n, "share": c / trials} for n, c in blockers[cid].most_common(4)],
        }
    return out
