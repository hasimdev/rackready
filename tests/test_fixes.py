import random
from datetime import date, timedelta

import pytest

from app import db
from app.engine import delay_cost, delay_order, fully_covered, schedule
from app.fixes import CannotApply, Fix, apply_fix, describe, find_fixes


@pytest.fixture(scope="module")
def sample():
    con = db.create(":memory:")
    yield db.load_state(con)
    con.close()


@pytest.fixture
def late(sample):
    """The demo: Dallas optics slip three weeks."""
    return delay_order(sample, "PO-4417", 21)


def test_demo_fixes_are_ranked_by_net_value(late):
    choices, _ = find_fixes(late)
    got = [(c.fix.kind, c.fix.donor, c.fix.cluster, c.fix.part, c.fix.qty, c.net, c.days) for c in choices]
    # 23 Dallas pod-days or 17 Columbus pod-days, at 288 x 24 x $2.50 = $17,280 a pod-day
    assert got == [
        ("swap", "PHX-1", "DAL-1", "optic", 1536, 23 * 17_280 - 6_000, 23),
        ("swap", "PHX-1", "CMH-1", "cdu", 1, 17 * 17_280 - 14_000, 17),
        ("expedite", None, "CMH-1", "cdu", 2, 12 * 17_280 - 38_000, 12),
        ("expedite", None, "DAL-1", "optic", 1536, 12 * 17_280 - 52_000, 12),
    ]


def test_every_ruled_out_site_has_a_reason(late):
    # Dallas needs 4 cooling units. It would get the fourth back on 5 Feb: live 22 Feb, target 12 Feb.
    _, out = find_fixes(late)
    assert {(r.donor, r.cluster, r.part): r.reason for r in out} == {
        ("CMH-1", "DAL-1", "optic"): "Its 512 optics are reserved: Assigned to a customer contract",
        ("DAL-1", "CMH-1", "cdu"): "Its pod 4 would be 10 days late",
    }


def test_two_swaps_bring_every_pod_back_on_time(late):
    """Optics take 4 days to arrive and the cooling unit takes 5."""
    state, spent = late, 0
    for _ in range(2):
        best = find_fixes(state)[0][0]
        state, spent = apply_fix(state, best.fix), spent + best.fix.cost
    assert spent == 20_000 and delay_cost(state, schedule(state)) == 0
    assert {l.part: l.due for l in state.lines if l.moved_by_us} == {
        "optic": date(2026, 12, 18), "cdu": date(2026, 12, 19)}
    assert find_fixes(state) == ([], [])


def test_the_donor_is_paid_back_in_full(late):
    total = lambda s, part: (sum(c.on_hand.get(part, 0) for c in s.clusters.values())
                             + sum(l.qty for l in s.lines if l.part == part))
    fix = find_fixes(late)[0][0].fix
    after = apply_fix(late, fix)
    assert total(after, "optic") == total(late, "optic")
    assert sum(l.qty for l in after.lines if l.site == "PHX-1" and l.part == "optic") == fix.qty
    assert late.clusters["PHX-1"].on_hand["optic"] == 1536  # the original plan is untouched


def test_equal_value_goes_to_the_donor_with_more_time_to_spare(late):
    s = late.model_copy(deep=True)
    twin = s.clusters["PHX-1"].model_copy(deep=True, update={"id": "AAA", "name": "Reno"})
    twin.pod_targets = [t - timedelta(days=20) for t in twin.pod_targets]
    for g in twin.gates:
        g.due -= timedelta(days=20)
    s.clusters["AAA"] = twin
    s.lines += [l.model_copy(update={"id": f"R-{l.id}", "po": f"R-{l.po}", "site": "AAA",
                                     "due": l.due - timedelta(days=20)})
                for l in late.lines if l.site == "PHX-1"]
    swaps = [c for c in find_fixes(s)[0] if c.fix.part == "optic" and c.fix.donor]
    assert [c.fix.donor for c in swaps] == ["PHX-1", "AAA"]
    assert swaps[0].net == swaps[1].net and swaps[0].spare_days == swaps[1].spare_days + 20


def test_a_smaller_swap_is_offered_when_the_full_amount_would_hurt_the_donor(late):
    s = late.model_copy(deep=True)
    phoenix = s.clusters["PHX-1"]
    for g in phoenix.gates:          # Phoenix pod 1 can start on 4 Jan, so it needs its own 512 optics
        if 1 in g.pods:
            g.due = date(2027, 1, 4)
    phoenix.pod_targets[0] = date(2027, 1, 29)
    best = next(c for c in find_fixes(s)[0] if c.fix.kind == "swap" and c.fix.part == "optic")
    assert best.fix.qty == 1024      # enough for two late Dallas pods, and 512 stay in Phoenix


def test_a_fix_that_costs_more_than_it_saves_is_not_offered(late):
    s = late.model_copy(deep=True)
    s.gpu_hour_value = 0.01
    choices, out = find_fixes(s)
    assert choices == [] and any(r.reason == "Wouldn't save more than it costs" for r in out)


def test_an_old_fix_is_refused_once_the_parts_are_gone(late):
    fix = find_fixes(late)[0][0].fix
    with pytest.raises(CannotApply):
        apply_fix(apply_fix(late, fix), fix)


def test_descriptions_read_naturally(late):
    titles = [describe(late, c.fix)[0] for c in find_fixes(late)[0]]
    assert titles == ["Swap 1,536 800G optics from Phoenix to Dallas",
                      "Swap 1 coolant distribution unit from Phoenix to Columbus",
                      "Expedite PO-4431 for Columbus", "Expedite PO-4417 for Dallas"]


def test_promises_hold_on_random_plans(sample):
    """No fix makes a donor late, uses reserved stock, loses parts or overstates its saving."""
    rng = random.Random(3)
    swaps = 0
    for _ in range(80):
        s = sample.model_copy(deep=True)
        for line in s.lines:
            line.due += timedelta(days=rng.randint(-20, 50))
        for c in s.clusters.values():
            for part in c.on_hand:
                c.on_hand[part] += rng.choice([0, 0, 2, 600])
            for g in c.gates:
                g.due += timedelta(days=rng.randint(-60, 10))
        before = schedule(s)
        for c in find_fixes(s)[0]:
            new = apply_fix(s, c.fix)
            after = schedule(new)
            assert fully_covered(after)
            assert c.saved == delay_cost(s, before) - delay_cost(new, after) > c.fix.cost
            if c.fix.donor:
                swaps += 1
                assert c.spare_days is not None
                assert all(a.days_late <= b.days_late for a, b in zip(after[c.fix.donor], before[c.fix.donor]))
                assert all(x.on_hand.get(p, 0) >= q for x in new.clusters.values() for p, q in x.reserved.items())
    assert swaps > 50
