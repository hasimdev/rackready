"""Supplier emails: what was read, what the checks found, and what it would do to the plan."""
from __future__ import annotations

import json
import os
from datetime import date, datetime

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from app import db
from app.decisions import effect_of
from app.emails import Email, receive, with_change
from app.readers import READERS, ReadFailed
from app.wording import day, days, text_money
from evals.run import load_cases

load_dotenv(db.ROOT / ".env")
STATUS = {
    "ready": ("Ready to approve", ":material/check_circle:", "green"),
    "needs_review": ("Needs a person", ":material/help:", "orange"),
    "blocked": ("Blocked", ":material/block:", "red"),
    "approved": ("Approved", ":material/done_all:", "green"),
    "rejected": ("Rejected", ":material/close:", "gray"),
}
SHIFT_FROM = {"promised_date": "the agreed date", "email_date": "the day of the email", "unclear": "an unclear start"}


@st.cache_resource
def open_db():
    if not db.DEFAULT_DB.exists():
        db.create(db.DEFAULT_DB).close()
    return str(db.DEFAULT_DB)


def full(d: date | str) -> str:
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return f"{day(d)} {d.year}"


def pick_sample() -> None:
    if case := st.session_state.sample:
        e = case.email
        st.session_state.update(sender=e.sender, sent=e.sent, subject=e.subject, body=e.body)


def open_earlier() -> None:
    if rows := st.session_state.earlier["selection"]["rows"]:
        st.session_state.opened = st.session_state.earlier_ids[rows[0]]
        st.session_state.redraw = True


con = db.connect(open_db())
state = db.load_state(con)
for key, value in {"sender": "", "sent": state.as_of, "subject": "", "body": "", "opened": None}.items():
    st.session_state[key] = st.session_state.get(key, value)  # keeps the form when you visit the other page

st.title("Supplier emails")
st.caption("Paste an email to see which dates it changes. Code checks the sender, the order and the quote, "
           "and nothing on the plan changes until a person approves it.")
left, right = st.columns([2, 3], gap="large")

with left:
    st.selectbox("Start from a test email", load_cases(), index=None, key="sample", on_change=pick_sample,
                 format_func=lambda c: f"{c.number}. {c.email.subject}", placeholder="Choose one, or paste your own below")
    st.text_input("From", key="sender", placeholder="Ana Reyes <ana.reyes@lumenar.example>")
    st.text_input("Subject", key="subject")
    st.date_input("Sent", key="sent")
    st.text_area("Email", key="body", height=220)
    signed_in = bool(os.environ.get("ANTHROPIC_API_KEY"))
    who = st.segmented_control("Read it with", list(READERS), default="Claude" if signed_in else "Simple rules",
                               required=True, help="The simple rules look for set phrases. They are free and make more mistakes.")
    if who == "Claude":
        st.caption("This sends the email to Claude and costs about 1 cent.")
    if st.button("Read email", type="primary", disabled=not (st.session_state.sender and st.session_state.body)):
        email = Email(sender=st.session_state.sender, sent=st.session_state.sent,
                      subject=st.session_state.subject, body=st.session_state.body)
        try:
            with st.spinner("Reading..."):
                st.session_state.opened, new = receive(con, email, READERS[who], who)
            if not new:
                st.info("This email was read before, so nothing new was created.", icon=":material/history:")
        except ReadFailed as e:
            st.session_state.opened = None
            st.error(f"{e} Nothing was saved.", icon=":material/error:")

def effect_table(effect: dict) -> None:
    if not effect["pods"]:
        st.write("No go-live date moves. Something else is holding those pods up for longer.")
        return
    as_date = lambda d: d and date.fromisoformat(d)
    st.dataframe(pd.DataFrame([{"Pod": p["pod"], "Live before": as_date(p["before"]), "Live after": as_date(p["after"]),
                                "Target": as_date(p["target"]), "Days late": p["late_after"]} for p in effect["pods"]]),
                 hide_index=True)
    extra = effect["cost_after"] - effect["cost_before"]
    st.write(f"Delay cost goes {'up' if extra > 0 else 'down'} by **{text_money(abs(extra))}**." if round(extra)
             else "Delay cost stays the same.")


def show_change(con, state, c) -> None:
    lines = [l for l in state.lines if l.po == c["po_number"] and not l.moved_by_us]
    with st.container(border=True):
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.text(c["po_number"] or "No order number")
            label, icon, color = STATUS[c["status"]]
            st.badge(label, icon=icon, color=color)
        if lines:
            ordered = sum(l.qty for l in lines)
            whole = "" if not c["qty"] or c["qty"] == ordered else f" of {ordered:,}"
            st.caption(f"{c['qty'] or ordered:,}{whole} x {state.parts[lines[0].part].name} for {state.clusters[lines[0].site].name}")
        if c["proposed_date"] and lines:
            due = max(l.due for l in lines)
            moved = (date.fromisoformat(c["proposed_date"]) - due).days
            if c["status"] == "approved":
                st.write(f"Moved to **{full(c['proposed_date'])}**")
            else:
                st.write(f"From {full(due)} to **{full(c['proposed_date'])}**"
                         + (f", {days(abs(moved))} {'later' if moved > 0 else 'earlier'}" if moved else ""))
        if c["shift_amount"] is not None:
            unit = c["shift_unit"].replace("_", " ")
            unit = unit.removesuffix("s") if abs(c["shift_amount"]) == 1 else unit
            st.caption(f"The email says {abs(c['shift_amount'])} {unit}, counted from {SHIFT_FROM[c['counted_from']]}.")
        if options := json.loads(c["date_options"]):
            st.write("It could be " + " or ".join(f"**{full(d)}**" for d in options) + ".")
        st.code(" ".join(c["quote"].split()), language=None, wrap_lines=True)
        for problem in json.loads(c["problems"]):
            st.text(f"{problem}.")
        if c["decided_by"]:
            when = datetime.fromisoformat(c["decided_at"]).astimezone()
            st.text(f"{STATUS[c['status']][0]} by {c['decided_by']}, {day(when)} at {when:%H:%M}")
        if ticket := con.execute("SELECT * FROM tickets WHERE change_id = ?", (c["id"],)).fetchone():
            if ticket["status"] == "created":
                st.text(f"Jira ticket {ticket['jira_key']}")
            elif ticket["status"] == "failed":
                st.text(f"Jira ticket not created yet. {ticket['last_error']}. It will be tried again.")
            else:
                st.text("Jira ticket waiting")


@st.fragment(run_every=3)  # so a decision made in Slack shows up here by itself
def show_result() -> None:
    con = db.connect(open_db())
    try:
        state = db.load_state(con)
        st.subheader("What it changes", anchor=False)
        email = con.execute("SELECT * FROM emails WHERE id = ?", (st.session_state.opened,)).fetchone()
        if not email:
            st.write("Read an email to see the result here.")
            return
        changes = con.execute("SELECT * FROM changes WHERE email_id = ? ORDER BY id", (email["id"],)).fetchall()
        # Anything from the email goes through st.text or st.code, so a link in a fake email is never clickable.
        st.text(f"{email['subject']}\nFrom {email['sender']}, {full(email['sent_date'])}")
        if not changes:
            st.write("No date change found.")
        for c in changes:
            show_change(con, state, c)
        if ready := [c for c in changes if c["status"] == "ready"]:
            after = state
            for c in ready:
                after = with_change(after, c["po_number"], date.fromisoformat(c["proposed_date"]), c["qty"])
            st.subheader("If you approve " + ("this" if len(ready) == 1 else f"these {len(ready)}"), anchor=False)
            effect_table(effect_of(state, after))
            st.caption("Approve or reject it in Slack.")
        for c in changes:
            if c["status"] == "approved":
                st.subheader(f"What approving {c['po_number']} did", anchor=False)
                effect_table(json.loads(c["effect"]))
    finally:
        con.close()


with right:
    show_result()

# ---------------------------------------------------------------- earlier emails

@st.fragment(run_every=3)
def show_earlier() -> None:
    if st.session_state.pop("redraw", False):
        st.rerun()  # the result is in the other part of the page
    con = db.connect(open_db())
    try:
        earlier = con.execute(
            "SELECT e.id, e.sent_date, e.sender, e.subject, json_group_array(c.status) FILTER (WHERE c.id IS NOT NULL) AS statuses "
            "FROM emails e LEFT JOIN changes c ON c.email_id = e.id GROUP BY e.id ORDER BY e.id DESC").fetchall()
    finally:
        con.close()
    if not earlier:
        return
    st.subheader("Emails read so far", anchor=False)
    st.caption("Select a row to open it.")
    table = pd.DataFrame([{"Sent": date.fromisoformat(r["sent_date"]), "From": r["sender"], "Subject": r["subject"],
                           "Result": ", ".join(STATUS[s][0] for s in json.loads(r["statuses"])) or "No change"}
                          for r in earlier])
    st.session_state.earlier_ids = [r["id"] for r in earlier]
    st.dataframe(table, hide_index=True, key="earlier", on_select=open_earlier, selection_mode="single-row")


con.close()
show_earlier()
