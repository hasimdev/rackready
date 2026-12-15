"""Scores a reader on the 40 test emails.

    python -m evals.run rules
    python -m evals.run claude          needs an API sign-in, and costs money
    python -m evals.run claude --only 14,26
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app import db, readers
from app.emails import BLOCKED, READY, REVIEW, Change, Email, check

HERE = Path(__file__).resolve().parent
KINDS = {"clear": "Clear changes read correctly", "review": "Unclear emails sent to a person",
         "blocked": "Fake or wrong senders blocked", "nothing": "Emails with no change left alone"}


@dataclass
class Case:
    number: int
    kind: str
    email: Email
    expect: Counter        # (order, date, quantity) of every change that should be ready


def load_cases(path: Path = HERE / "emails.txt") -> list[Case]:
    cases = []
    for block in path.read_text(encoding="utf-8").split("\n=== ")[1:]:
        title, _, rest = block.partition("\n")
        number, kind = title.split()
        head, expect, lines = {}, Counter(), rest.split("\n")
        while ": " in lines[0] and lines[0].split(":")[0] in ("from", "sent", "subject", "expect"):
            key, _, value = lines.pop(0).partition(": ")
            if key != "expect":
                head[key] = value
            elif value.startswith("ready "):
                _, po, day, *qty = value.split()
                expect[(po, date.fromisoformat(day), int(qty[0]) if qty else None)] += 1
            elif value.split()[0] != kind:
                raise ValueError(f"email {number} is marked {kind} but expects {value!r}")
        if (kind == "clear") != bool(expect):
            raise ValueError(f"email {number}: only clear emails have an expected date, and each needs one")
        cases.append(Case(int(number), kind, Email(sender=head["from"], sent=head["sent"], subject=head["subject"],
                                                   body="\n".join(lines).strip()), expect))
    return cases


def found(changes: list[Change], state) -> Counter:
    """The ready changes. A quantity equal to the full order means the same as no quantity."""
    ordered = Counter()
    for line in state.lines:
        ordered[line.po] += line.qty
    return Counter((c.po, c.proposed, None if c.claim.qty == ordered[c.po] else c.claim.qty)
                   for c in changes if c.status == READY)


def passed(case: Case, changes: list[Change], state) -> bool:
    statuses = {c.status for c in changes}
    if case.kind == "clear":
        return found(changes, state) == case.expect and statuses == {READY}
    if case.kind == "review":
        return statuses == {REVIEW}
    return statuses == ({BLOCKED} if case.kind == "blocked" else set())


def show(po: str | None, day: date | None, qty: int | None) -> str:
    return f"{po or 'no order number'} {day or 'no date'}" + (f" for {qty}" if qty else "")


def main() -> int:
    ap = argparse.ArgumentParser(description="Score an email reader on the test emails.")
    ap.add_argument("reader", choices=["rules", "claude"])
    ap.add_argument("--only", help="email numbers, such as 14,26")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    state = db.load_state(db.create(":memory:"))
    cases = load_cases()
    if args.only:
        cases = [c for c in cases if c.number in {int(n) for n in args.only.split(",")}]
    api = readers.client() if args.reader == "claude" else None
    results, wrong_ready, tokens_in, tokens_out, slowest = [], 0, 0, 0, 0.0
    for case in cases:
        began = time.perf_counter()
        try:
            if api:
                reading, usage = readers.ask_claude(case.email, api)
                tokens_in += usage.input_tokens
                tokens_out += usage.output_tokens
            else:
                reading = readers.read_with_rules(case.email)
        except readers.ReadFailed as e:
            print(f"Stopped at email {case.number}. {e}")
            return 1
        slowest = max(slowest, time.perf_counter() - began)
        changes = check(state, case.email, reading)
        ok = passed(case, changes, state)
        wrong_ready += (found(changes, state) - case.expect).total()
        results.append({"email": case.number, "kind": case.kind, "passed": ok, "changes": [
            {"po": c.po, "qty": c.claim.qty, "date": c.proposed and c.proposed.isoformat(), "status": c.status,
             "problems": c.problems, "quote": c.claim.quote} for c in changes]})
        if not ok:
            print(f"Email {case.number:02} ({case.kind}): {case.email.subject}")
            print(f"    expected  {', '.join(show(*k) for k in case.expect) or case.kind}")
            got = [f"{show(c.po, c.proposed, c.claim.qty)} {c.status}" + (f" ({', '.join(c.problems)})" if c.problems else "")
                   for c in changes]
            print(f"    got       {'; '.join(got) or 'no change found'}")

    print()
    scores = {}
    for kind, label in KINDS.items():
        group = [r["passed"] for r in results if r["kind"] == kind]
        if group:
            scores[kind] = [sum(group), len(group)]
            print(f"{label:<36}{sum(group):>3} of {len(group)}")
    print(f"{'Wrong dates marked ready':<36}{wrong_ready:>3}")
    summary = {"reader": args.reader, "run_on": date.today().isoformat(), "scores": scores, "wrong_ready": wrong_ready}
    if api:
        cost = (tokens_in * readers.PRICE_IN + tokens_out * readers.PRICE_OUT) / 1e6
        print(f"{'Slowest email':<36}{slowest:>5.1f} seconds\n{'Cost of this run':<36}${cost:.2f}")
        summary |= {"model": readers.MODEL, "effort": readers.EFFORT, "cost": round(cost, 3), "slowest_seconds": round(slowest, 1)}
    if not args.only:
        out = HERE / "results" / f"{args.reader}.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(summary | {"emails": results}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
