import random
from datetime import date, timedelta

import pytest

from app import db
from app.engine import (delay_cost, delay_order, demand_through, pod_delay_cost, pods_without_a_date,
                        schedule)
from app.models import Cluster, Gate, InstallStep, Part, PoLine, State, Supplier
from app.report import render


@pytest.fixture(scope="module")
def sample():
    con = db.create(":memory:")
    yield db.load_state(con)
    con.close()


d = lambda text: date.fromisoformat(text)

# Worked out on paper from the CSV files. The steps are in docs/04-date-engine.md.
#  cluster, pod, can start,    live,         late, waiting for,                 gain
BY_HAND = [
    ("DAL-1", 1, "2026-12-18", "2027-01-04", 0, "Power on, pods 1-2", 4),
    ("DAL-1", 2, "2027-01-08", "2027-01-25", 0, "800G optic", 21),
    ("DAL-1", 3, "2027-01-22", "2027-02-08", 0, "Power on, pods 3-4", 2),
    ("DAL-1", 4, "2027-01-22", "2027-02-08", 0, "Power on, pods 3-4", 2),
    ("PHX-1", 1, "2027-03-12", "2027-03-29", 0, "Power on, pod 1", 28),
    ("PHX-1", 2, "2027-04-09", "2027-04-26", 0, "Power on, pods 2-3", 35),
    ("PHX-1", 3, "2027-04-09", "2027-04-26", 0, "Power on, pods 2-3", 35),
    ("CMH-1", 1, "2027-02-05", "2027-02-22", 17, "Coolant distribution unit", 21),
    ("CMH-1", 2, "2027-02-05", "2027-02-22", 0, "Coolant distribution unit", 7),
]


@pytest.mark.parametrize("cluster,pod,start,live,late,blocker,gain", BY_HAND)
def test_sample_dates_match_hand_calculation(sample, cluster, pod, start, live, late, blocker, gain):
    p = schedule(sample)[cluster][pod - 1]
    assert (p.ready, p.live, p.days_late, p.days_gained) == (d(start), d(live), late, gain)
    assert [n.name for n in p.blockers] == [blocker]


def test_install_steps_follow_each_other(sample):
    p = schedule(sample)["DAL-1"][0]
    assert p.steps == (("Rack and stack", d("2026-12-24")), ("Cabling", d("2026-12-28")),
                       ("Burn-in", d("2027-01-04")))


def test_optics_slip_shifts_the_blocker(sample):
    late = delay_order(sample, "PO-4417", 21)
    pods = schedule(late)["DAL-1"]
    assert [p.days_late for p in pods] == [0, 17, 3, 3]
    assert [p.blockers[0].name for p in pods[1:]] == ["800G optic"] * 3
    assert [p.days_gained for p in pods[1:]] == [42, 7, 7]
    assert delay_cost(late, schedule(late)) == 691_200
    assert next(l for l in sample.lines if l.po == "PO-4417").due == d("2027-01-08")  # original untouched


def test_gain_is_what_really_happens_when_the_blocker_is_fixed(sample):
    late = delay_order(sample, "PO-4417", 21)
    fixed = late.model_copy(deep=True)
    next(l for l in fixed.lines if l.po == "PO-4417").due = fixed.as_of
    for before, after in zip(schedule(late)["DAL-1"][1:], schedule(fixed)["DAL-1"][1:]):
        assert (before.live - after.live).days == before.days_gained


def test_report_does_not_list_parts_already_in_stock_as_blockers(sample):
    text = render(sample)
    assert "gains 4 days, and everything else is ready" in text and "Spine switch" not in text


def test_tied_blockers_are_all_named(sample):
    tied = delay_order(sample, "PO-4417", 14)  # 22 Jan, the same day as power for pods 3-4
    p = schedule(tied)["DAL-1"][2]
    assert [n.name for n in p.blockers] == ["800G optic", "Power on, pods 3-4"]
    assert p.days_gained == 2


def tiny(**changes) -> State:
    """One cluster, two pods, one part, one install step of 10 days."""
    base = dict(
        as_of="2026-12-14", gpu_hour_value=2, install_steps=[InstallStep(name="Install", days=10)],
        parts={"x": Part(id="x", name="Part X")},
        suppliers={"s": Supplier(id="s", name="Sup", email_domain="s.example")},
        clusters={"A": Cluster(id="A", name="A", gpus_per_pod=10, per_pod={"x": 5}, on_hand={"x": 5},
                               pod_targets=["2026-12-24", "2026-12-24"])},
        lines=[])
    return State.model_validate({**base, **changes})


def order(qty, due, n=1):
    return PoLine(id=f"P{n}/1", po=f"P{n}", supplier="s", part="x", site="A", qty=qty, due=due)


def test_first_pod_is_served_first_and_short_supply_gives_no_date():
    s = tiny(lines=[order(3, "2026-12-20")])
    one, two = schedule(s)["A"]
    assert one.live == d("2026-12-24") and one.days_late == 0
    assert two.live is None and two.blockers[0].source == "2 more needed on order"
    assert pods_without_a_date(schedule(s)) == [two]
    with pytest.raises(ValueError):
        pod_delay_cost(s, two)
    assert "no date. Part X: 2 more needed on order" in render(s)
    assert "Not counted: 1 pod with no date" in render(s)


def test_split_deliveries_count_from_the_one_that_completes_the_pod():
    s = tiny(lines=[order(3, "2026-12-30", 1), order(2, "2027-01-05", 2)])
    assert schedule(s)["A"][1].ready == d("2027-01-05")


def test_overdue_order_is_flagged_and_counts_from_today():
    s = tiny(lines=[order(5, "2026-12-01")])
    two = schedule(s)["A"][1]
    assert two.ready == s.as_of and two.needs[0].overdue
    assert "overdue" in render(s)


def test_overdue_milestone_is_flagged_unless_done():
    for done in (False, True):
        s = tiny()
        s.clusters["A"].gates = [Gate(id="g", name="Power", supplier="s", due="2026-12-01", pods=[1], done=done)]
        need = next(n for n in schedule(s)["A"][0].needs if n.key == "g")
        assert need.ready == s.as_of and need.overdue is not done


def walk_the_calendar(s: State, cid: str) -> list[date | None]:
    """A second way to get the answer: go day by day and see what is on site.

    Shares no code with the engine apart from the data."""
    c = s.clusters[cid]
    starts: list[date | None] = []
    for n in range(1, len(c.pod_targets) + 1):
        found = None
        for offset in range(200):
            today = s.as_of + timedelta(days=offset)
            enough = True
            for part in s.parts:
                arrived = sum(l.qty for l in s.lines if l.site == cid and l.part == part and l.due <= today)
                used = c.shared.get(part, 0) + sum(c.per_pod.get(part, 0) for _ in range(n))
                enough &= c.on_hand.get(part, 0) + arrived >= used
            if enough and all(g.done or g.due <= today for g in c.gates if n in g.pods):
                found = today
                break
        starts.append(found and found + timedelta(days=sum(x.days for x in s.install_steps)))
    return starts


def test_engine_agrees_with_a_day_by_day_simulation(sample):
    for cid in sample.clusters:
        assert [p.live for p in schedule(sample)[cid]] == walk_the_calendar(sample, cid)
    rng = random.Random(42)
    undated = 0
    for _ in range(100):
        s = sample.model_copy(deep=True)
        for line in s.lines:
            line.due += timedelta(days=rng.randint(-60, 60))
            line.qty = max(1, line.qty + rng.randint(-line.qty, line.qty))
        for c in s.clusters.values():
            for part in c.on_hand:
                c.on_hand[part] = rng.randint(0, c.on_hand[part])
            for g in c.gates:
                g.due += timedelta(days=rng.randint(-40, 40))
                g.done = rng.random() < 0.2
        sched = schedule(s)
        undated += len(pods_without_a_date(sched))
        for cid in s.clusters:
            assert [p.live for p in sched[cid]] == walk_the_calendar(s, cid)
    assert undated > 30  # the random cases really do include shortages
