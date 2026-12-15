"""Finds fixes for late pods, checks them and ranks them.

A fix is either a swap with another site or a faster delivery of the late order.
Every fix is tried on a copy of the plan, so its effect is measured, never guessed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from .engine import Pod, delay_cost, demand_through, fully_covered, schedule
from .models import PoLine, State


class CannotApply(ValueError):
    pass


@dataclass(frozen=True)
class Fix:
    kind: str                  # "swap" or "expedite"
    cluster: str               # the site that gets helped
    part: str
    qty: int
    cost: int
    donor: str | None = None   # swap: the site that gives the parts
    line: str | None = None    # expedite: the order line


@dataclass(frozen=True)
class Move:
    """One pod whose go-live date changes."""
    cluster: str
    pod: int
    before: date
    after: date


@dataclass(frozen=True)
class Choice:
    fix: Fix
    saved: float               # delay cost removed
    days: int                  # late pod-days removed
    moves: tuple[Move, ...]
    spare_days: int | None     # swap: days the donor has left before it needs the parts

    @property
    def net(self) -> float:
        return self.saved - self.fix.cost

    @property
    def cost_per_day(self) -> float:
        return self.fix.cost / self.days


@dataclass(frozen=True)
class RuledOut:
    cluster: str
    part: str
    donor: str
    reason: str


def find_fixes(state: State) -> tuple[list[Choice], list[RuledOut]]:
    """Every fix worth doing, best first, plus the sites that can't help and why."""
    before = schedule(state)
    choices: list[Choice] = []
    ruled_out: list[RuledOut] = []
    for cid, pods in before.items():
        for part, amounts in _shortages(state, pods).items():
            for donor in state.clusters:
                if donor != cid:
                    result = _best_swap(state, before, cid, part, donor, amounts)
                    (choices if isinstance(result, Choice) else ruled_out).append(result)
            for line in state.lines:
                if line.site == cid and line.part == part and line.expedite and line.due > state.as_of:
                    fix = Fix("expedite", cid, part, line.qty, line.expedite.cost, line=line.id)
                    choice = _try(state, before, fix)
                    if choice.net > 0:
                        choices.append(choice)
    choices.sort(key=_rank)
    return choices, ruled_out


def _rank(c: Choice):
    """Most net value first. On a tie, the donor with the most time to spare."""
    return (-c.net, -(c.spare_days if c.spare_days is not None else -1), c.fix.donor or "", c.fix.line or "")


def _shortages(state: State, pods: list[Pod]) -> dict[str, list[int]]:
    """For each part that arrives too late: how many units would cover each late pod."""
    cluster = state.clusters[pods[0].cluster]
    out: dict[str, set[int]] = {}
    for pod in pods:
        if pod.days_late == 0:
            continue
        start_by = max(pod.target - timedelta(days=state.install_days), state.as_of)
        for part in dict.fromkeys([*cluster.shared, *cluster.per_pod]):
            here = cluster.on_hand.get(part, 0) + sum(
                l.qty for l in state.lines if l.site == cluster.id and l.part == part and l.due <= start_by)
            if (short := demand_through(cluster, part, pod.number) - here) > 0:
                out.setdefault(part, set()).add(short)
    return {part: sorted(amounts) for part, amounts in out.items()}


def _best_swap(state, before, cid: str, part: str, donor: str, amounts: list[int]) -> Choice | RuledOut:
    """Try covering one late pod, then two, and so on. Keep the amount worth most."""
    site, unit = state.clusters[donor], state.parts[part].unit
    out = lambda why: RuledOut(cid, part, donor, why)
    held, free = site.on_hand.get(part, 0), site.can_give(part)
    if held == 0:
        return out("Has none in stock")
    if free == 0:
        return out(f"Its {held:,} {unit} are reserved: {site.reserved_reason.get(part, 'no reason given')}")
    on_order = sum(l.qty for l in state.lines if l.site == cid and l.part == part and not l.moved_by_us)
    if on_order == 0:
        return out(f"{state.clusters[cid].name} has nothing on order to pay it back with")
    best, reason = None, "Wouldn't save more than it costs"
    for qty in sorted({min(a, free, on_order) for a in amounts}):
        fix = Fix("swap", cid, part, qty, state.parts[part].move_cost, donor=donor)
        try:
            choice = _try(state, before, fix)
        except CannotApply as e:
            reason = str(e)
            continue
        if choice.net > 0 and (best is None or choice.net > best.net):
            best = choice
    return best or out(reason)


def _try(state: State, before: dict[str, list[Pod]], fix: Fix) -> Choice:
    new = apply_fix(state, fix)
    after = schedule(new)
    late = lambda sched: sum(p.days_late or 0 for pods in sched.values() for p in pods)
    moves = tuple(Move(cid, b.number, b.live, a.live) for cid, pods in before.items()
                  for b, a in zip(pods, after[cid]) if b.live and a.live and b.live != a.live)
    spare = None
    if fix.donor:
        spare = min((p.target - timedelta(days=state.install_days) - n.ready).days
                    for p in after[fix.donor] for n in p.needs if n.key == fix.part)
    return Choice(fix, delay_cost(state, before) - delay_cost(new, after),
                  late(before) - late(after), moves, spare)


def apply_fix(state: State, fix: Fix) -> State:
    """Return a new plan with the fix applied. The original is left alone."""
    new = state.model_copy(deep=True)
    if fix.kind == "expedite":
        line = next((l for l in new.lines if l.id == fix.line), None)
        if line is None or line.expedite is None or line.site != fix.cluster:
            raise CannotApply("This order can no longer be expedited")
        line.due = max(new.as_of, line.due - timedelta(days=line.expedite.days_saved))
        line.expedite = None
        return new

    donor, part = new.clusters[fix.donor], new.parts[fix.part]
    if donor.can_give(fix.part) < fix.qty:
        raise CannotApply(f"{donor.name} no longer has {fix.qty:,} {part.unit} to give")
    donor.on_hand[fix.part] -= fix.qty
    new.lines.append(PoLine(
        id=_new_id(new, "MOVE"), po="MOVE", supplier="internal", part=fix.part, site=fix.cluster,
        qty=fix.qty, due=new.as_of + timedelta(days=part.move_days), moved_by_us=True))
    _pay_back(new, fix)
    _check_donor(state, new, fix)
    return new


def _pay_back(new: State, fix: Fix) -> None:
    """Redirect the helped site's latest orders to the donor."""
    left = fix.qty
    for line in sorted((l for l in new.lines if l.site == fix.cluster and l.part == fix.part
                        and not l.moved_by_us), key=lambda l: (l.due, l.id), reverse=True):
        if left == 0:
            break
        take = min(left, line.qty)
        left -= take
        if take == line.qty:
            line.site = fix.donor
        else:
            line.qty -= take
            new.lines.append(line.model_copy(update={
                "id": _new_id(new, line.po), "site": fix.donor, "qty": take, "expedite": None}))
    if left:
        raise CannotApply("There isn't enough on order to pay the site back")


def _check_donor(old: State, new: State, fix: Fix) -> None:
    """Helping another site must never make the donor late, or later than it was."""
    was, now = schedule(old)[fix.donor], schedule(new)
    if not fully_covered({fix.donor: now[fix.donor]}) and fully_covered({fix.donor: was}):
        raise CannotApply("It would be left without enough parts")
    for a, b in zip(was, now[fix.donor]):
        if (b.days_late or 0) > (a.days_late or 0):
            raise CannotApply(f"Its pod {b.number} would be {b.days_late} days late")


def _new_id(state: State, stem: str) -> str:
    used = {l.id for l in state.lines}
    n = 1
    while f"{stem}/{n}" in used:
        n += 1
    return f"{stem}/{n}"


def describe(state: State, fix: Fix) -> tuple[str, str]:
    """A title and one plain sentence for people to read."""
    part, site = state.parts[fix.part], state.clusters[fix.cluster].name
    one = fix.qty == 1
    name = part.name if part.name[:2].isupper() or part.name[0].isdigit() else part.name[0].lower() + part.name[1:]
    amount = f"{fix.qty:,} {name}{'' if one else 's'}"
    if fix.kind == "expedite":
        line = next(l for l in state.lines if l.id == fix.line)
        return (f"Expedite {line.po} for {site}",
                f"{state.suppliers[line.supplier].name} delivers {amount} {line.expedite.days_saved} days sooner.")
    donor = state.clusters[fix.donor].name
    return (f"Swap {amount} from {donor} to {site}",
            f"{donor} ships {'it' if one else 'them'} now, to arrive in {part.move_days} days. "
            f"{site}'s late order goes to {donor} instead.")
