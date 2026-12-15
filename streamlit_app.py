"""RackReady dashboard.   streamlit run streamlit_app.py"""
from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from app import db
from app.engine import Need, Pod, delay_cost, delay_order, pods_without_a_date, schedule
from app.fixes import CannotApply, Fix, apply_fix, describe, find_fixes
from app.models import State

st.set_page_config(page_title="RackReady", page_icon=":material/dns:", layout="wide")

WAITING = "Waiting"
DEMO = ("PO-4417", 21)


@st.cache_data
def load_plan(changed: float | None) -> State:
    """`changed` is the database's modified time, so an edit reloads the plan."""
    con = db.connect(db.DEFAULT_DB) if changed else db.create(":memory:")
    try:
        return db.load_state(con)
    finally:
        con.close()


def day(d) -> str:
    return f"{d.day} {d:%b}"


def days(n: int) -> str:
    return f"{n} day" if n == 1 else f"{n} days"


def money(x: float) -> str:
    return f"{'-' if x < 0 else ''}${abs(x):,.0f}"


def text_money(x: float) -> str:
    """For sentences. Streamlit reads a bare $ as the start of a formula."""
    return money(x).replace("$", r"\$")


def names(needs: tuple[Need, ...]) -> str:
    return " and ".join(n.name + (" (overdue)" if n.overdue else "") for n in needs)


def late_days(sched) -> int:
    return sum(p.days_late or 0 for pods in sched.values() for p in pods)


def apply_plan(state: State, fixes: list[Fix]) -> tuple[State, list[Fix]]:
    """Apply the chosen fixes in order. Drop any that no longer fit."""
    kept = []
    for fix in fixes:
        try:
            state = apply_fix(state, fix)
            kept.append(fix)
        except CannotApply:
            pass
    return state, kept


def start_over() -> None:
    st.session_state.fixes = []


def set_delay(po: str | None, n: int) -> None:
    st.session_state.late_po, st.session_state.late_by = po, n
    start_over()


# ---------------------------------------------------------------- inputs

st.session_state.setdefault("fixes", [])
st.session_state.setdefault("late_po", None)
st.session_state.setdefault("late_by", 21)

saved = load_plan(db.DEFAULT_DB.stat().st_mtime if db.DEFAULT_DB.exists() else None)
orders = {l.po: f"{l.po}: {l.qty:,} {saved.parts[l.part].name}, {saved.clusters[l.site].name}"
          for l in saved.lines if not l.moved_by_us}

with st.sidebar:
    st.subheader("What if an order is late?")
    po = st.selectbox("Order", list(orders), format_func=orders.get, key="late_po",
                      placeholder="No change", on_change=start_over)
    late_by = st.number_input("Days late", 1, 180, key="late_by", on_change=start_over, disabled=po is None)
    if po:
        st.button("Clear the delay", icon=":material/undo:", on_click=set_delay, args=(None, 21))
    else:
        st.button("Try the demo delay", icon=":material/play_arrow:", on_click=set_delay, args=DEMO,
                  help="Dallas optics arrive three weeks late")
    st.subheader("Cost of delay")
    rate = st.number_input("Value of one GPU hour ($)", 0.10, 50.0, saved.gpu_hour_value, 0.25, format="%.2f",
                           help="Used to price late days. The default is below public rental rates.")
    st.caption("Nothing here is saved. Every company, price and date is made up.")

state = saved.model_copy(update={"gpu_hour_value": rate})
if po:
    state = delay_order(state, po, int(late_by))
start = schedule(state)
plan, st.session_state.fixes = apply_plan(state, st.session_state.fixes)
now = schedule(plan)
spent = sum(f.cost for f in st.session_state.fixes)

# ---------------------------------------------------------------- headline

st.title("RackReady")
st.caption(f"When each GPU cluster can go live, and what is holding it up. Plan as of {day(plan.as_of)} {plan.as_of.year}.")

cost, cost_before = delay_cost(plan, now), delay_cost(state, start)
all_pods = [p for pods in now.values() for p in pods]
chosen = bool(st.session_state.fixes)
with st.container(horizontal=True):
    st.metric("Delay cost", money(cost), money(cost - cost_before) if chosen else None,
              delta_color="inverse", border=True, help="Late days x GPUs x 24 hours x the value of a GPU hour")
    st.metric("Pods late", f"{sum(bool(p.days_late) for p in all_pods)} of {len(all_pods)}", border=True)
    st.metric("Late days, all pods", late_days(now), late_days(now) - late_days(start) if chosen else None,
              delta_color="inverse", border=True)
    st.metric("Cost of chosen fixes", money(spent), border=True)
if undated := pods_without_a_date(now):
    st.warning(f"{len(undated)} pods have no date because not enough parts are on order. "
               "Their delay cost is unknown and isn't included.", icon=":material/help:")


# ---------------------------------------------------------------- clusters

def worst_pod(pods: list[Pod]) -> Pod:
    """The pod to talk about: no date first, then most days late, then last to go live."""
    return max(pods, key=lambda p: (p.live is None, p.days_late or 0, p.live or p.target))


for column, (cid, pods) in zip(st.columns(len(now)), now.items()):
    with column.container(border=True, height="stretch"):
        p, late = worst_pod(pods), sum(bool(p.days_late) for p in pods)
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.subheader(plan.clusters[cid].name, anchor=False)
            if any(x.live is None for x in pods):
                st.badge("No date", icon=":material/help:", color="orange")
            elif late:
                st.badge(f"{late} of {len(pods)} pods late", icon=":material/error:", color="red")
            else:
                st.badge("On time", icon=":material/check_circle:", color="green")
        if p.live is None:
            st.write(f"Pod {p.number}: {p.blockers[0].name}, {p.blockers[0].source}.")
            continue
        st.write(f"Fully live **{day(max(x.live for x in pods))}**")
        st.write(f"Pod {p.number} is waiting for **{names(p.blockers)}** until {day(p.ready)}"
                 + (f" and will be {days(p.days_late)} late." if p.days_late else "."))
        if p.next_blockers and p.days_gained:
            ready = p.next_blockers[0].ready <= plan.as_of
            then = "then nothing else is in the way" if ready else f"then {names(p.next_blockers)} take{'s' if len(p.next_blockers) == 1 else ''} over"
            st.caption(f"Fixing it gains {days(p.days_gained)}, {then}.")

# ---------------------------------------------------------------- timeline

dark = st.context.theme.type == "dark"
steps = [s.name for s in plan.install_steps]
colors = ["#4a4a4a" if dark else "#d9dce1", "#84b9f3", "#338ced", "#1757ac"]
ink, muted = ("#efefef", "#9c9c9c") if dark else ("#191919", "#666666")
bars, marks = [], []
for cid, pods in now.items():
    for p, old in zip(pods, start[cid]):
        row = f"{plan.clusters[cid].name} {p.number}"
        status = "no date" if p.live is None else f"{days(p.days_late)} late" if p.days_late else "on time"
        marks.append({"Pod": row, "Target": pd.Timestamp(p.target), "Status": status,
                      "Before": pd.Timestamp(old.live) if old.live and old.live != p.live else pd.NaT,
                      "End": pd.Timestamp(max(d for d in (p.live, p.target, old.live) if d))})
        if p.live:
            begin = plan.as_of
            for name, end in [(WAITING, p.ready), *p.steps]:
                bars.append({"Pod": row, "Step": name, "From": pd.Timestamp(begin), "To": pd.Timestamp(end),
                             "Detail": names(p.blockers) if name == WAITING else ""})
                begin = end
order = [m["Pod"] for m in marks]
bars, marks = pd.DataFrame(bars), pd.DataFrame(marks)

with st.container(border=True):
    st.subheader("Timeline", anchor=False)
    st.caption("The upright line is the target date." + (" The circle is the go-live date before your fixes."
                                                         if marks["Before"].notna().any() else ""))
    y = alt.Y("Pod:N", sort=order, title=None, axis=alt.Axis(ticks=False, domain=False, labelPadding=8))
    tip_date = lambda f: alt.Tooltip(f"{f}:T", format="%d %b %Y")
    base = alt.Chart(marks)
    chart = alt.layer(
        alt.Chart(bars).mark_bar(height=14, stroke="#191919" if dark else "#ffffff", strokeWidth=2).encode(
            y=y, x=alt.X("From:T", title=None, axis=alt.Axis(format="%d %b", grid=True, tickCount="month")),
            x2="To:T",
            color=alt.Color("Step:N", sort=None, title=None, legend=alt.Legend(orient="top", columns=2),
                            scale=alt.Scale(domain=[WAITING, *steps], range=colors)),
            tooltip=["Pod:N", "Step:N", tip_date("From"), tip_date("To"), alt.Tooltip("Detail:N", title="Waiting for")]),
        base.transform_filter("isValid(datum.Before)").mark_point(size=70, strokeWidth=2, color=muted, opacity=1).encode(
            y=y, x="Before:T", tooltip=["Pod:N", alt.Tooltip("Before:T", title="Before fixes", format="%d %b %Y")]),
        base.mark_tick(height=26, thickness=7, color="#191919" if dark else "#ffffff", opacity=1).encode(
            y=y, x="Target:T"),
        base.mark_tick(height=24, thickness=3, color=ink, opacity=1).encode(
            y=y, x="Target:T", tooltip=["Pod:N", tip_date("Target")]),
        base.mark_text(align="left", dx=10, color=ink, fontSize=12).encode(y=y, x="End:T", text="Status:N"),
    ).properties(height=34 * len(order) + 60).configure_view(strokeWidth=0)
    st.altair_chart(chart)
    with st.expander("Show as a table"):
        st.dataframe(pd.DataFrame([{
            "Pod": f"{plan.clusters[p.cluster].name} {p.number}", "Waiting for": names(p.blockers),
            "Can start": p.ready, **{f"{n} done": d for n, d in p.steps[:-1]}, "Live": p.live,
            "Target": p.target, "Days late": p.days_late, "Gain if fixed": p.days_gained} for p in all_pods]),
            hide_index=True)

# ---------------------------------------------------------------- fixes

choices, ruled_out = find_fixes(plan)
left, right = st.columns([3, 2], gap="medium")
with left:
    st.subheader("Fixes, best first", anchor=False)
    if not choices:
        late = late_days(now) or undated
        st.write("No swap or faster delivery would save more than it costs." if late else "Every pod is on time.")
    for i, c in enumerate(choices):
        title, detail = describe(plan, c.fix)
        with st.container(border=True):
            heading, action = st.columns([3, 1], vertical_alignment="center")
            heading.markdown(f"**{title}**")
            if action.button("Add to plan", key=f"add{i}", type="primary" if i == 0 else "secondary", width="stretch"):
                st.session_state.fixes = [*st.session_state.fixes, c.fix]
                st.rerun()
            st.write(f"Saves **{text_money(c.net)}** after its {text_money(c.fix.cost)} cost. "
                     f"Removes {days(c.days)} of delay at {text_money(c.cost_per_day)} a day.")
            st.caption(detail + (f" {plan.clusters[c.fix.donor].name} still has {days(c.spare_days)} to spare."
                                 if c.spare_days is not None else ""))
            st.caption("Moves " + "; ".join(
                f"{plan.clusters[m.cluster].name} {m.pod} from {day(m.before)} to {day(m.after)}" for m in c.moves))
with right:
    st.subheader("Your plan", anchor=False)
    if not chosen:
        st.write("Add a fix to see what it does to every site.")
    step = state
    for i, fix in enumerate(st.session_state.fixes):
        with st.container(border=True):
            text, action = st.columns([3, 1], vertical_alignment="center")
            text.write(f"{describe(step, fix)[0]}, {text_money(fix.cost)}")
            if action.button("Remove", key=f"remove{i}", type="tertiary"):
                st.session_state.fixes.pop(i)
                st.rerun()
        step = apply_fix(step, fix)
    if chosen:
        st.write(f"Spend {text_money(spent)} to avoid {text_money(cost_before - cost)} of delay.")
    if ruled_out:
        st.subheader("Sites that can't help", anchor=False)
        for r in ruled_out:
            st.markdown(f"**{plan.clusters[r.donor].name}**, {plan.parts[r.part].name} "
                        f"for {plan.clusters[r.cluster].name}")
            st.caption(f"{r.reason}.")
