"""Approve, reject or correct a change. Each one is a single database transaction, so it happens fully or not at all."""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date

from . import db
from .emails import shift, supplier_of, with_change
from .engine import delay_cost, schedule
from .models import State


class NotAllowed(Exception):
    """The decision was refused. The message is written for the person who clicked."""


@contextmanager
def _transaction(con: sqlite3.Connection):
    con.execute("BEGIN IMMEDIATE")  # take the write lock first, so two clicks can't both read "ready"
    with con:
        yield


def get(con: sqlite3.Connection, change_id: int) -> sqlite3.Row:
    row = con.execute("SELECT c.*, e.sender, e.sent_date, e.subject FROM changes c JOIN emails e ON e.id = c.email_id "
                      "WHERE c.id = ?", (change_id,)).fetchone()
    if row is None:
        raise NotAllowed("This change no longer exists.")
    return row


def version(change: sqlite3.Row) -> str:
    """Identifies what a person saw, so a click on an out-of-date card can't approve something else."""
    seen = f"{change['po_number']}|{change['qty']}|{change['proposed_date']}"
    return hashlib.sha256(seen.encode()).hexdigest()[:12]


def effect_of(before: State, after: State) -> dict:
    """Which pods move, and what it does to the delay cost."""
    was, now = schedule(before), schedule(after)
    iso = lambda d: d and d.isoformat()
    return {"pods": [{"cluster": k, "pod": f"{before.clusters[k].name} {a.number}", "before": iso(a.live), "after": iso(b.live),
                      "target": iso(b.target), "late_before": a.days_late, "late_after": b.days_late}
                     for k in was for a, b in zip(was[k], now[k]) if a.live != b.live],
            "cost_before": delay_cost(before, was), "cost_after": delay_cost(after, now)}


def preview(state: State, change: sqlite3.Row) -> dict:
    return effect_of(state, with_change(state, change["po_number"], date.fromisoformat(change["proposed_date"]), change["qty"]))


def makes_later(effect: dict) -> list[dict]:
    """Pods that are late after the change, and later than they were."""
    return [p for p in effect["pods"] if p["late_after"] and p["late_after"] > (p["late_before"] or 0)]


ALREADY = {"approved": "already approved", "rejected": "already rejected"}


def approve(con: sqlite3.Connection, change_id: int, who: str, seen: str | None = None) -> bool:
    """Move the order and queue the ticket. Returns False if it was already approved."""
    out_of_date = None
    with _transaction(con):
        c = get(con, change_id)
        if c["status"] == "approved":
            return False
        if c["status"] != "ready":
            raise NotAllowed({"rejected": f"This was already rejected by {c['decided_by']}.",
                              "blocked": "The sender check failed, so nobody can approve this.",
                              "needs_review": "This has to be corrected before it can be approved."}[c["status"]])
        if seen is not None and seen != version(c):
            raise NotAllowed("This change was corrected after your card was drawn. Look at the new details, then approve.")
        state = db.load_state(con)
        if out_of_date := _out_of_date(con, c, state):
            con.execute("UPDATE changes SET status = 'needs_review', problems = ? WHERE id = ?",
                        (json.dumps([out_of_date]), change_id))
            db.record(con, "system", "sent back for review", {"change": change_id, "reason": out_of_date})
        else:
            after = with_change(state, c["po_number"], date.fromisoformat(c["proposed_date"]), c["qty"])
            effect = effect_of(state, after)
            _save_lines(con, c["po_number"], after)
            con.execute("UPDATE changes SET status = 'approved', decided_by = ?, "
                        "decided_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), effect = ? WHERE id = ?",
                        (who, json.dumps(effect), change_id))
            con.execute("INSERT INTO tickets (change_id, label) VALUES (?, ?)",
                        (change_id, f"rackready-{secrets.token_hex(6)}"))
            if makes_later(effect):
                con.execute("INSERT INTO notices (change_id) VALUES (?)", (change_id,))
            db.record(con, who, "change approved", {"change": change_id, "po": c["po_number"], "qty": c["qty"],
                                                    "new_date": c["proposed_date"], "effect": effect})
    if out_of_date:
        raise NotAllowed(f"{out_of_date}. Check it and correct it first.")
    return True


def _out_of_date(con: sqlite3.Connection, c: sqlite3.Row, state: State) -> str | None:
    """Something else was approved for this order after the email was read."""
    newer = con.execute(
        "SELECT 1 FROM changes o JOIN emails e ON e.id = o.email_id WHERE o.po_number = ? AND o.status = 'approved' "
        "AND o.email_id <> ? AND (e.sent_date, e.id) > (?, ?)",
        (c["po_number"], c["email_id"], c["sent_date"], c["email_id"])).fetchone()
    if newer:
        return "A newer email about this order was already approved"
    due = [l for l in state.lines if l.po == c["po_number"] and not l.moved_by_us]
    if c["qty"] and c["qty"] > sum(l.qty for l in due):
        return "The order is now for fewer units than this change"
    if c["counted_from"] == "promised_date" and not c["stated_date"] and not _corrected(con, c["id"]):
        if date.fromisoformat(c["proposed_date"]) not in {shift(l.due, c["shift_amount"], c["shift_unit"]) for l in due}:
            return "The agreed date this delay was counted from has changed"
    return None


def _corrected(con: sqlite3.Connection, change_id: int) -> bool:
    return con.execute("SELECT 1 FROM history WHERE action = 'change corrected' AND details ->> 'change' = ?",
                       (change_id,)).fetchone() is not None


def _save_lines(con: sqlite3.Connection, po: str, after: State) -> None:
    saved = {r["id"]: r for r in con.execute("SELECT * FROM order_lines WHERE po_number = ?", (po,))}
    for line in (l for l in after.lines if l.po == po and not l.moved_by_us):
        if line.id in saved:
            con.execute("UPDATE order_lines SET qty = ?, promised_date = ? WHERE id = ?",
                        (line.qty, line.due.isoformat(), line.id))
        else:  # part of a line moved, so it becomes two. The original date comes from the line it was split from.
            source = next(r for r in saved.values() if (r["part_id"], r["cluster_id"]) == (line.part, line.site))
            con.execute("INSERT INTO order_lines (id, po_number, supplier_id, part_id, cluster_id, qty, original_date, "
                        "promised_date, expedite_days, expedite_cost) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (line.id, po, source["supplier_id"], line.part, line.site, line.qty, source["original_date"],
                         line.due.isoformat(), source["expedite_days"], source["expedite_cost"]))


def reject(con: sqlite3.Connection, change_id: int, who: str) -> bool:
    """Returns False if it was already rejected."""
    with _transaction(con):
        c = get(con, change_id)
        if c["status"] == "rejected":
            return False
        if c["status"] == "approved":
            raise NotAllowed(f"This was already approved by {c['decided_by']}.")
        if c["status"] == "blocked":
            raise NotAllowed("This is blocked, so there is nothing to reject.")
        con.execute("UPDATE changes SET status = 'rejected', decided_by = ?, "
                    "decided_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?", (who, change_id))
        db.record(con, who, "change rejected", {"change": change_id, "po": c["po_number"]})
    return True


def correct(con: sqlite3.Connection, change_id: int, who: str, po: str, new_date: date, qty: int | None) -> None:
    """A person fills in what was missing or wrong. The change still has to be approved."""
    with _transaction(con):
        c = get(con, change_id)
        if c["status"] not in ("needs_review", "ready"):
            raise NotAllowed(f"This is {ALREADY.get(c['status'], 'blocked')}, so it can't be corrected.")
        state = db.load_state(con)
        if po not in orders_from(state, c["sender"]):
            raise NotAllowed(f"{po} isn't an order with this supplier.")
        ordered = sum(l.qty for l in state.lines if l.po == po and not l.moved_by_us)
        if qty is not None and not 0 < qty <= ordered:
            raise NotAllowed(f"The quantity has to be between 1 and {ordered:,}.")
        if new_date < max(state.as_of, date.fromisoformat(c["sent_date"])):
            raise NotAllowed("The new date has already passed.")
        if qty == ordered:
            qty = None
        con.execute("UPDATE changes SET po_number = ?, qty = ?, proposed_date = ?, date_options = '[]', problems = '[]', "
                    "status = 'ready' WHERE id = ?", (po, qty, new_date.isoformat(), change_id))
        db.record(con, who, "change corrected", {
            "change": change_id, "problems": json.loads(c["problems"]),
            "before": {"po": c["po_number"], "qty": c["qty"], "date": c["proposed_date"]},
            "after": {"po": po, "qty": qty, "date": new_date.isoformat()}})


def orders_from(state: State, sender: str) -> list[str]:
    """The orders this sender's company holds."""
    supplier = supplier_of(state, sender)
    return sorted({l.po for l in state.lines if supplier and l.supplier == supplier.id and not l.moved_by_us})
