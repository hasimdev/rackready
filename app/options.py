"""Finds fixes for late pods and picks the best set within a budget."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from itertools import combinations

from .engine import Pod, delay_cost, demand_through, fully_covered, schedule
from .models import PoLine, State

MAX_FIXES = 4


class CannotApply(ValueError):
    pass


@dataclass(frozen=True)
class Fix:
    id: str
    kind: str       # "swap", "expedite" or "alternate"
    cluster: str
    part: str
    qty: int
    cost: int
    title: str
    detail: str
    donor: str | None = None
    ref: str | None = None   # line id or alternate id


def _short_by(state: State, pods: list[Pod], part: str) -> int:
    """Units missing to get every late pod's share of this part on site in time."""
    cluster = state.clusters[pods[0].cluster]
    worst = 0
    for pod in pods:
        if pod.days_late == 0:
            continue
        latest = max(pod.target - timedelta(days=state.install_days), state.as_of)
        have = cluster.on_hand.get(part, 0) + sum(
            l.qty for l in state.lines if l.site == cluster.id and l.part == part and l.due <= latest)
        worst = max(worst, demand_through(cluster, part, pod.number) - have)
    return worst


def find_fixes(state: State, sched: dict[str, list[Pod]] | None = None) -> list[Fix]:
    sched = sched or schedule(state)
    fixes: list[Fix] = []
    for cid, pods in sched.items():
        cluster = state.clusters[cid]
        for part_id in dict.fromkeys([*cluster.shared, *cluster.per_pod]):
            short = _short_by(state, pods, part_id)
            if short <= 0:
                continue
            part = state.parts[part_id]
            on_order = sum(l.qty for l in state.lines
                           if l.site == cid and l.part == part_id and not l.moved_by_us)
            for donor in state.clusters.values():
                qty = min(short, donor.can_give(part_id), on_order)
                if donor.id == cid or qty <= 0:
                    continue
                fixes.append(Fix(
                    f"swap:{part_id}:{donor.id}>{cid}:{qty}", "swap", cid, part_id, qty, part.move_cost,
                    f"Swap {qty:,} {part.unit} with {donor.name}",
                    f"{donor.name} ships {qty:,} from stock now. {cluster.name}'s late order is "
                    f"redirected to {donor.name} to pay it back.", donor=donor.id))
            for line in state.lines:
                if line.site == cid and line.part == part_id and line.expedite:
                    e = line.expedite
                    fixes.append(Fix(
                        f"expedite:{line.id}", "expedite", cid, part_id, line.qty, e.cost,
                        f"Expedite {line.po}", f"{state.suppliers[line.supplier].name} ships "
                        f"{line.qty:,} {part.unit} {e.days_saved} days earlier.", ref=line.id))
            for alt in state.alternates:
                qty = min(short, alt.qty)
                if alt.part == part_id and qty > 0:
                    days = alt.lead_days + alt.requal_days
                    fixes.append(Fix(
                        f"alternate:{alt.id}:{cid}:{qty}", "alternate", cid, part_id, qty,
                        round(alt.unit_premium * qty),
                        f"Buy {qty:,} from {state.suppliers[alt.supplier].name}",
                        f"{alt.name}. Usable in {days} days, including {alt.requal_days} to requalify.",
                        ref=alt.id))
    return fixes


def apply_fix(state: State, fix: Fix) -> State:
    """Return a new state with the fix applied. The input is left alone."""
    s = state.model_copy(deep=True)
    part = s.parts[fix.part]
    if fix.kind == "expedite":
        line = next((l for l in s.lines if l.id == fix.ref), None)
        if line is None or line.expedite is None:
            raise CannotApply(f"{fix.ref} can no longer be expedited")
        line.due = max(s.as_of, line.due - timedelta(days=line.expedite.days_saved))
        line.expedite = None
    elif fix.kind == "alternate":
        alt = next(a for a in s.alternates if a.id == fix.ref)
        if alt.qty < fix.qty:
            raise CannotApply(f"{alt.name} has only {alt.qty} left")
        alt.qty -= fix.qty
        s.lines.append(PoLine(
            id=_new_id(s, f"ALT-{alt.id}"), po=f"ALT-{alt.id}", supplier=alt.supplier, part=fix.part,
            site=fix.cluster, qty=fix.qty, due=s.as_of + timedelta(days=alt.lead_days + alt.requal_days)))
    else:
        donor = s.clusters[fix.donor]
        if donor.can_give(fix.part) < fix.qty:
            raise CannotApply(f"{donor.name} no longer has {fix.qty} {part.unit}")
        donor.on_hand[fix.part] -= fix.qty
        s.lines.append(PoLine(
            id=_new_id(s, "MOVE"), po="MOVE", supplier="internal", part=fix.part, site=fix.cluster,
            qty=fix.qty, due=s.as_of + timedelta(days=part.move_days), moved_by_us=True))
        _redirect(s, fix)
    return s


def _redirect(s: State, fix: Fix) -> None:
    """Send the receiver's latest orders to the donor to replace what it gave up."""
    left = fix.qty
    lines = sorted((l for l in s.lines if l.site == fix.cluster and l.part == fix.part
                    and not l.moved_by_us), key=lambda l: l.due, reverse=True)
    for line in lines:
        if left == 0:
            return
        take = min(left, line.qty)
        left -= take
        if take == line.qty:
            line.site = fix.donor
        else:
            line.qty -= take
            s.lines.append(line.model_copy(update={
                "id": _new_id(s, line.po), "site": fix.donor, "qty": take, "expedite": None}))
    if left:
        raise CannotApply("Not enough on order to pay the donor site back")


def _new_id(s: State, stem: str) -> str:
    used = {l.id for l in s.lines}
    n = 1
    while f"{stem}/{n}" in used:
        n += 1
    return f"{stem}/{n}"


def evaluate(state: State, fixes: list[Fix]) -> dict:
    before = schedule(state)
    after_state = state
    for fix in fixes:
        after_state = apply_fix(after_state, fix)
    after = schedule(after_state)
    if not fully_covered(after):
        raise CannotApply("This would leave a pod without enough parts on order")
    saved = delay_cost(state, before) - delay_cost(after_state, after)
    cost = sum(f.cost for f in fixes)
    moves = []
    for cid, pods in before.items():
        for old, new in zip(pods, after[cid]):
            if old.live != new.live:
                moves.append({"cluster": cid, "pod": old.number, "before": old.live, "after": new.live,
                              "days": (old.live - new.live).days, "target": old.target,
                              "late_after": new.days_late})
    return {"state": after_state, "saved": saved, "cost": cost, "net": saved - cost, "moves": moves}


def best_plan(state: State, budget: int) -> dict:
    """Try every set of up to MAX_FIXES fixes. The candidate list is short enough."""
    candidates = [f for f in find_fixes(state) if f.cost <= budget]
    best, best_key = None, (0.0, 0, 0)
    for size in range(1, min(MAX_FIXES, len(candidates)) + 1):
        for combo in combinations(candidates, size):
            if sum(f.cost for f in combo) > budget:
                continue
            try:
                result = evaluate(state, list(combo))
            except CannotApply:
                continue
            key = (result["net"], -size, -result["cost"])
            if result["net"] > 0 and (best is None or key > best_key):
                best, best_key = {"fixes": list(combo), **result}, key
    return best or {"fixes": [], **evaluate(state, [])}
