"""Supplier emails: what was read, what the checks found, and what it would do to the plan."""
from __future__ import annotations

import json
import os
from datetime import date

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from app import db
from app.emails import Email, receive, with_change
from app.engine import delay_cost, schedule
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

with right:
    if not st.session_state.opened:
        st.subheader("What it changes", anchor=False)
        st.write("Read an email to see the result here.")
    elif email := con.execute("SELECT * FROM emails WHERE id = ?", (st.session_state.opened,)).fetchone():
        changes = con.execute("SELECT * FROM changes WHERE email_id = ? ORDER BY id", (email["id"],)).fetchall()
        st.subheader("What it changes", anchor=False)
        # Anything from the email goes through st.text or st.code, so a link in a fake email is never clickable.
        st.text(f"{email['subject']}\nFrom {email['sender']}, {full(email['sent_date'])}")
        if not changes:
            st.write("No date change found.")
        for c in changes:
            with st.container(border=True):
                lines = [l for l in state.lines if l.po == c["po_number"]]
                with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                    st.text(c["po_number"] or "No order number")
                    label, icon, color = STATUS[c["status"]]
                    st.badge(label, icon=icon, color=color)
                if lines:
                    amount = f"{c['qty'] or sum(l.qty for l in lines):,}"
                    whole = "" if not c["qty"] or c["qty"] == sum(l.qty for l in lines) else f" of {sum(l.qty for l in lines):,}"
                    st.caption(f"{amount}{whole} x {state.parts[lines[0].part].name} for {state.clusters[lines[0].site].name}")
                if c["proposed_date"] and lines:
                    moved = (date.fromisoformat(c["proposed_date"]) - max(l.due for l in lines)).days
                    way = f", {days(abs(moved))} {'later' if moved > 0 else 'earlier'}" if moved else ""
                    st.write(f"From {full(max(l.due for l in lines))} to **{full(c['proposed_date'])}**{way}")
                if c["shift_amount"] is not None:
                    unit = c["shift_unit"].replace("_", " ").removesuffix("" if abs(c["shift_amount"]) != 1 else "s")
                    st.caption(f"The email says {abs(c['shift_amount'])} {unit}, counted from {SHIFT_FROM[c['counted_from']]}.")
                if options := json.loads(c["date_options"]):
                    st.write("It could be " + " or ".join(f"**{full(d)}**" for d in options) + ".")
                st.code(" ".join(c["quote"].split()), language=None, wrap_lines=True)
                for problem in json.loads(c["problems"]):
                    st.text(f"{problem}.")
        if ready := [c for c in changes if c["status"] == "ready"]:
            after = state
            for c in ready:
                after = with_change(after, c["po_number"], date.fromisoformat(c["proposed_date"]), c["qty"])
            was, then = schedule(state), schedule(after)
            rows = [{"Pod": f"{state.clusters[k].name} {a.number}", "Live now": a.live, "Live after": b.live,
                     "Target": b.target, "Days late": b.days_late}
                    for k in was for a, b in zip(was[k], then[k]) if a.live != b.live]
            st.subheader("If you approve " + ("this" if len(ready) == 1 else f"these {len(ready)}"), anchor=False)
            if rows:
                st.dataframe(pd.DataFrame(rows), hide_index=True)
                extra = delay_cost(after, then) - delay_cost(state, was)
                if round(extra):
                    st.write(f"Delay cost goes {'up' if extra > 0 else 'down'} by **{text_money(abs(extra))}**.")
                else:
                    st.write("Delay cost stays the same.")
            else:
                st.write("No go-live date moves. Something else is holding those pods up for longer.")

# ---------------------------------------------------------------- earlier emails

earlier = con.execute(
    "SELECT e.id, e.sent_date, e.sender, e.subject, json_group_array(c.status) FILTER (WHERE c.id IS NOT NULL) AS statuses "
    "FROM emails e LEFT JOIN changes c ON c.email_id = e.id GROUP BY e.id ORDER BY e.id DESC").fetchall()
con.close()
if earlier:
    st.subheader("Emails read so far", anchor=False)
    table = pd.DataFrame([{"Sent": date.fromisoformat(r["sent_date"]), "From": r["sender"], "Subject": r["subject"],
                           "Result": ", ".join(STATUS[s][0] for s in json.loads(r["statuses"])) or "No change"}
                          for r in earlier])
    st.caption("Select a row to open it.")
    st.dataframe(table, hide_index=True, key="earlier", on_select=open_earlier, selection_mode="single-row")
    st.session_state.earlier_ids = [r["id"] for r in earlier]
