"""Turns what a reader found in a supplier's email into checked date changes.

A reader (Claude, or the simple rules) reports what the email says. Everything after that is here:
working out the date, checking the sender, the order and the quote, and saving the result.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import re
import sqlite3
from collections.abc import Callable
from datetime import date, timedelta
from email.utils import parseaddr
from typing import Literal

from pydantic import BaseModel, Field

from . import db
from .models import State

READY, REVIEW, BLOCKED = "ready", "needs_review", "blocked"


class Email(BaseModel):
    sender: str
    sent: date
    subject: str
    body: str
    message_id: str = ""

    def model_post_init(self, _) -> None:
        if not self.message_id:  # pasted text has no ID, so the same text always gets the same one
            text = "\n".join([self.sender, self.sent.isoformat(), self.subject, self.body])
            self.message_id = "text-" + hashlib.sha256(text.encode()).hexdigest()[:24]


class Claim(BaseModel):
    """One change the supplier says will happen, as written. Nothing here is calculated."""
    po_number: str | None = Field(description="The order number as written. Null if the email gives none.")
    part_of_order: bool = Field(description="True if only some of the order's units get this date.")
    qty: int | None = Field(description="How many units get this date, if the email gives a number. Otherwise null.")
    timing: Literal["arrival", "shipping", "approximate", "not_given"] = Field(description=(
        "arrival: an exact delivery date, or an exact length of delay. shipping: the date goods leave the supplier. "
        "approximate: a week, a month or a vague phrase. not_given: the order is changing but no new date is given."))
    stated_date: date | None = Field(description=(
        "The exact calendar date, if the email writes one. If it leaves out the year, use the next such date after "
        "the email was sent. Null for a length of delay or an approximate time."))
    shift_amount: int | None = Field(description=(
        "The number in a length of delay, such as 3 for 'three weeks late'. Negative if earlier. Otherwise null."))
    shift_unit: Literal["days", "business_days", "weeks", "months"] | None
    counted_from: Literal["promised_date", "email_date", "unclear"] | None = Field(description=(
        "What a length of delay is counted from. promised_date: 'three weeks late', 'later than agreed'. "
        "email_date: 'two weeks from today'. unclear: it could be either, as in 'pushed out two weeks'. "
        "Null if there is no length of delay."))
    quote: str = Field(description="The sentence or table row that says this, copied exactly, in its own language.")
    doubt: str | None = Field(description=(
        "What a person should check, in one short sentence, if the email contradicts itself or can be read two ways. "
        "Otherwise null."))


class Reading(BaseModel):
    changes: list[Claim]


class Change(BaseModel):
    claim: Claim
    po: str | None
    proposed: date | None
    options: list[date] = []     # dates for a person to choose from
    problems: list[str] = []
    status: str


Reader = Callable[[Email], Reading]


# ---------------------------------------------------------------- reading text

def own_words(body: str) -> str:
    """The email without the older messages quoted under it."""
    return "\n".join(line for line in body.splitlines() if not line.lstrip().startswith(">"))


def squash(text: str) -> str:
    return " ".join(text.split())


NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())} | {"a": 1, "an": 1}


def numbers_in(text: str) -> set[int]:
    words = re.findall(r"[a-z]+|\d+", text.lower())
    return {int(w) if w.isdigit() else NUMBER_WORDS[w] for w in words if w.isdigit() or w in NUMBER_WORDS}


MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTH = "|".join(MONTHS)


def dates_in(text: str) -> list[date]:
    """Dates written in full in English or as 2027-02-03."""
    found = [(m.start(), m[1], m[2], m[3]) for m in re.finditer(r"\b(\d{4})-(\d\d)-(\d\d)\b", text)]
    found += [(m.start(), m[3], MONTHS[m[1].lower()], m[2])
              for m in re.finditer(rf"\b({MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", text, re.I)]
    found += [(m.start(), m[3], MONTHS[m[2].lower()], m[1])
              for m in re.finditer(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({MONTH})\s+(\d{{4}})\b", text, re.I)]
    dates = []
    for _, y, m, d in sorted(found):
        try:
            dates.append(date(int(y), int(m), int(d)))
        except ValueError:
            pass
    return dates


def two_way_dates(text: str) -> list[date]:
    """02/03/2027 is 3 February in the US and 2 March in Europe. Returns both."""
    for a, b, y in re.findall(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b", text):
        a, b, y = int(a), int(b), int(y)
        if a != b and 1 <= a <= 12 and 1 <= b <= 12:
            return sorted([date(y, a, b), date(y, b, a)])
    return []


# ---------------------------------------------------------------- dates

def shift(start: date, amount: int, unit: str) -> date:
    if unit == "days":
        return start + timedelta(days=amount)
    if unit == "weeks":
        return start + timedelta(weeks=amount)
    if unit == "months":
        months = start.year * 12 + start.month - 1 + amount
        year, month = divmod(months, 12)
        return date(year, month + 1, min(start.day, calendar.monthrange(year, month + 1)[1]))
    step, left = (1 if amount > 0 else -1), abs(amount)   # business days: skip weekends, not holidays
    while left:
        start += timedelta(days=step)
        left -= start.weekday() < 5
    return start


# ---------------------------------------------------------------- checks

def po_key(text: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper()).removeprefix("PO")


def domain_of(sender: str) -> str:
    return parseaddr(sender)[1].rpartition("@")[2].lower()


def supplier_of(state: State, sender: str):
    return next((s for s in state.suppliers.values() if s.email_domain.lower() == domain_of(sender)), None)


def check(state: State, email: Email, reading: Reading) -> list[Change]:
    """Work out each date and list everything a person has to look at. A claim that changes nothing is dropped."""
    domain, supplier = domain_of(email.sender), supplier_of(state, email.sender)
    orders = {}
    for line in state.lines:
        if not line.moved_by_us:
            orders.setdefault(po_key(line.po), []).append(line)
    changes = [c for claim in reading.changes if (c := _check_one(state, email, claim, supplier, orders, domain))]
    _check_together(changes, orders)
    for c in changes:
        if c.status != BLOCKED:
            c.status = REVIEW if c.problems or not c.proposed else READY
    return changes


def _check_one(state, email, claim, supplier, orders, domain) -> Change | None:
    lines = orders.get(po_key(claim.po_number), [])
    po = lines[0].po if lines else claim.po_number
    promised = max((l.due for l in lines), default=None)
    ordered = sum(l.qty for l in lines)
    problems, options, status = [], [], REVIEW

    # Who sent it. Nobody can approve past this one.
    if supplier is None:
        status = BLOCKED
        problems.append(f"{domain or 'The sender'} isn't a supplier's email domain")
    elif lines and lines[0].supplier != supplier.id:
        status = BLOCKED
        problems.append(f"{po} is with {state.suppliers[lines[0].supplier].name}, but {supplier.name} sent this")

    # Which order, and how much of it.
    if not claim.po_number:
        problems.append("The email doesn't give an order number")
    elif not lines:
        problems.append(f"There is no order {claim.po_number}")
    if claim.part_of_order and claim.qty is None:
        problems.append("Only part of the order is changing, and the email doesn't say how many")
    if claim.qty is not None and claim.qty <= 0:
        problems.append("The quantity isn't a positive number")
    elif claim.qty and lines and claim.qty > ordered:
        problems.append(f"The email says {claim.qty:,} units, but the order is for {ordered:,}")

    # Is the quote really there, and does it contain the number the reader gave?
    quote = squash(claim.quote)
    if not quote or not any(quote in squash(t) for t in (own_words(email.body), email.subject)):
        problems.append("The quoted sentence isn't in the email")

    # The date.
    proposed = None
    if claim.timing == "shipping":
        problems.append("This is a shipping date, not an arrival date")
    elif claim.timing == "approximate":
        problems.append("The email gives only a rough date")
    elif two_way := two_way_dates(quote):   # whether or not the reader picked one
        options = two_way
        problems.append("The date can be read two ways")
    elif claim.timing == "not_given":
        problems.append("The email doesn't give a new date")
    elif claim.stated_date:
        proposed = claim.stated_date
        if proposed.day not in numbers_in(quote):
            problems.append("The date isn't in the quoted sentence")
        if any(d != claim.stated_date for d in dates_in(email.subject)):
            problems.append("The subject line gives a different date")
    if claim.shift_amount is not None and claim.shift_unit and claim.timing == "arrival":
        agreed = sorted({l.due for l in lines})  # more than one if the order was split earlier
        starts = {"promised_date": agreed, "email_date": [email.sent]}.get(claim.counted_from, [*agreed, email.sent])
        shifted = sorted({shift(s, claim.shift_amount, claim.shift_unit) for s in starts})
        if abs(claim.shift_amount) not in numbers_in(quote):
            problems.append("The length of the delay isn't in the quoted sentence")
        if claim.stated_date:
            if claim.stated_date not in shifted:
                problems.append("The date and the length of the delay don't match")
        elif claim.counted_from != "unclear" and len(shifted) == 1:
            proposed = shifted[0]
        elif claim.counted_from == "promised_date":
            options = shifted
            if len(agreed) > 1:
                problems.append("Parts of this order have different agreed dates")
        else:
            options = shifted
            problems.append("It isn't clear if the delay counts from the agreed date or from the day of the email")
    if not proposed and not options and claim.timing == "arrival":
        problems.append("The email doesn't give a new date")
    if proposed and proposed < max(state.as_of, email.sent):
        problems.append("The new date has already passed")
    if claim.doubt:
        problems.append(claim.doubt.strip().rstrip("."))

    if status != BLOCKED and not problems and proposed == promised:
        return None  # "still on schedule"
    return Change(claim=claim, po=po, proposed=proposed, options=options, problems=problems, status=status)


def _check_together(changes: list[Change], orders) -> None:
    """Checks that need every change in the email."""
    for po in {c.po for c in changes if c.po}:
        same = [c for c in changes if c.po == po]
        if len(same) < 2:
            continue
        ordered = sum(l.qty for l in orders.get(po_key(po), []))
        problem = None
        if any(c.claim.qty is None for c in same):
            problem = "The email gives this order more than one date"
        elif ordered and sum(c.claim.qty for c in same) > ordered:
            problem = "The quantities add up to more than the order"
        for c in same:
            if problem and problem not in c.problems:
                c.problems.append(problem)


# ---------------------------------------------------------------- effect and storage

def with_change(state: State, po: str, new_date: date, qty: int | None = None) -> State:
    """The plan if this change were approved. A part-quantity comes off the earliest units on the order."""
    state = state.model_copy(deep=True)
    lines = sorted((l for l in state.lines if l.po == po and not l.moved_by_us), key=lambda l: l.due)
    if not lines:
        raise ValueError(f"there is no order {po}")
    left = sum(l.qty for l in lines) if qty is None else qty
    for line in lines:
        take = min(left, line.qty)
        if not take:
            break
        left -= take
        if take < line.qty:
            n = sum(l.po == po for l in state.lines) + 1
            state.lines.append(line.model_copy(update={"id": f"{po}/{n}", "qty": take, "due": new_date}))
            line.qty -= take
        else:
            line.due = new_date
    return state


def receive(con: sqlite3.Connection, email: Email, read: Reader, reader_name: str) -> tuple[int, bool]:
    """Read, check and save an email. Returns its ID and whether it was new.

    The email and its changes are saved together after reading, so a failed read leaves nothing behind
    and can be tried again.
    """
    find = lambda: con.execute("SELECT id FROM emails WHERE message_id = ?", (email.message_id,)).fetchone()
    if row := find():
        return row["id"], False
    changes = check(db.load_state(con), email, read(email))
    try:
        with con:
            email_id = con.execute(
                "INSERT INTO emails (message_id, sender, sent_date, subject, body) VALUES (?, ?, ?, ?, ?)",
                (email.message_id, email.sender, email.sent.isoformat(), email.subject, email.body)).lastrowid
            for c in changes:
                k = c.claim
                dated = k.shift_amount is not None and k.shift_unit and k.counted_from
                con.execute(
                    "INSERT INTO changes (email_id, po_number, qty, stated_date, shift_amount, shift_unit, counted_from, "
                    "quote, proposed_date, date_options, problems, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (email_id, c.po, k.qty if k.qty and k.qty > 0 else None,
                     k.stated_date and k.stated_date.isoformat(),
                     *((k.shift_amount, k.shift_unit, k.counted_from) if dated else (None, None, None)),
                     k.quote, c.proposed and c.proposed.isoformat(),
                     json.dumps([d.isoformat() for d in c.options]), json.dumps(c.problems), c.status))
            db.record(con, reader_name, "email read", {
                "email": email_id, "changes": [{"po": c.po, "status": c.status} for c in changes]})
    except sqlite3.IntegrityError:
        if row := find():  # another process saved the same email while we were reading
            return row["id"], False
        raise
    return email_id, True
