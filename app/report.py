"""Prints go-live dates.

    python -m app.report                       today's plan
    python -m app.report --delay PO-4417 21    what if that order is 21 days late?
"""
from __future__ import annotations

import argparse
import sys

from . import db
from .engine import Need, delay_cost, delay_order, pods_without_a_date, schedule
from .models import State


def _names(needs: tuple[Need, ...]) -> str:
    return ", ".join(n.name + (" (overdue)" if n.overdue else "") for n in needs)


def render(state: State) -> str:
    day = lambda d: d.strftime("%d %b")
    sched = schedule(state)
    out = [f"Plan as of {state.as_of:%d %b %Y}"]
    for cid, pods in sched.items():
        out.append(f"\n{state.clusters[cid].name}")
        for p in pods:
            if p.live is None:
                short = "; ".join(f"{n.name}: {n.source}" for n in p.blockers)
                out.append(f"  Pod {p.number}  no date. {short}")
                continue
            status = f"{p.days_late} days late" if p.days_late else "on time"
            out.append(f"  Pod {p.number}  live {day(p.live)}, target {day(p.target)}, {status}")
            out.append("         " + ", ".join(f"{name.lower()} done {day(d)}" for name, d in p.steps[:-1]))
            line = f"         waiting for {_names(p.blockers)} on {day(p.ready)}"
            if p.next_blockers:
                line += f". Fixing it gains {p.days_gained} days"
                nothing_left = p.next_blockers[0].ready <= state.as_of and not any(
                    n.overdue for n in p.next_blockers)
                line += ", and everything else is ready" if nothing_left else f", then: {_names(p.next_blockers)}"
            out.append(line)
    out.append(f"\nDelay cost: ${delay_cost(state, sched):,.0f} at ${state.gpu_hour_value:.2f} per GPU hour")
    if missing := pods_without_a_date(sched):
        out.append(f"Not counted: {len(missing)} pod{'s' if len(missing) > 1 else ''} with no date")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description="Show when each pod goes live and what is holding it up.")
    ap.add_argument("--delay", nargs=2, metavar=("PO", "DAYS"), help="try a later date without saving it")
    args = ap.parse_args()
    con = db.connect(db.DEFAULT_DB) if db.DEFAULT_DB.exists() else db.create(":memory:")
    state = db.load_state(con)
    con.close()
    if args.delay:
        try:
            state = delay_order(state, args.delay[0], int(args.delay[1]))
        except (KeyError, ValueError) as e:
            print(e.args[0])
            return 1
    print(render(state))
    return 0


if __name__ == "__main__":
    sys.exit(main())
