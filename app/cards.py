"""What a change looks like in Slack.

Text from an email only ever goes into plain text or a quote element. Slack doesn't turn those into links or
mentions, so a supplier can't put a working link or an @channel into the card.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date

from .decisions import makes_later, orders_from, preview, version
from .models import State
from .wording import day, days, money

APPROVE, REJECT, CORRECT, CORRECT_FORM = "approve", "reject", "correct", "correct_form"


def plain(text: str, limit: int = 2900) -> dict:
    return {"type": "plain_text", "text": text if len(text) <= limit else text[:limit - 3] + "...", "emoji": False}


def section(text: str) -> dict:
    return {"type": "section", "text": plain(text)}


def small(text: str) -> dict:
    return {"type": "context", "elements": [plain(text)]}


def button(label: str, action: str, value: str, style: str | None = None) -> dict:
    return {"type": "button", "text": plain(label, 75), "action_id": action, "value": value} | ({"style": style} if style else {})


def full(d: str) -> str:
    d = date.fromisoformat(d)
    return f"{day(d)} {d.year}"


def pod_lines(effect: dict) -> str:
    when = lambda d: day(date.fromisoformat(d)) if d else "no date"
    lines = [f"{p['pod']}: {when(p['before'])} to {when(p['after'])}, "
             + (f"{days(p['late_after'])} late" if p["late_after"] else "on time" if p["after"] else "not enough on order")
             for p in effect["pods"]]
    change = effect["cost_after"] - effect["cost_before"]
    if round(change):
        lines.append(f"Delay cost goes {'up' if change > 0 else 'down'} by {money(abs(change))}")
    return "\n".join(lines) or "No go-live date moves. Something else is holding those pods up for longer."


def card(state: State, c: sqlite3.Row, ticket: sqlite3.Row | None, ticket_link: str | None = None,
         jira_on: bool = True) -> tuple[str, list[dict]]:
    """The notification text and the blocks."""
    lines = [l for l in state.lines if l.po == c["po_number"] and not l.moved_by_us]
    po = c["po_number"] if lines else "An order"
    if c["status"] == "blocked":
        title = "Blocked: the sender check failed"
    elif c["status"] == "needs_review":
        title = f"{po} needs a person to check it"
    else:
        title = f"{po} moves to {full(c['proposed_date'])}" if c["proposed_date"] else f"{po}: no date"
    blocks = [{"type": "header", "text": plain(title, 150)}]
    if lines:
        ordered = sum(l.qty for l in lines)
        amount = f"{c['qty']:,} of {ordered:,}" if c["qty"] and c["qty"] < ordered else f"{ordered:,}"
        now = "" if c["status"] == "approved" else f", now due {' and '.join(sorted({full(l.due.isoformat()) for l in lines}))}"
        blocks.append(section(f"{amount} x {state.parts[lines[0].part].name} for {state.clusters[lines[0].site].name}{now}"))
    blocks.append({"type": "rich_text", "elements": [{"type": "rich_text_quote", "elements": [
        {"type": "text", "text": " ".join(c["quote"].split())[:2900] or "(no quote)"}]}]})
    blocks.append(small(f"{c['sender']}, {full(c['sent_date'])}"))
    if problems := json.loads(c["problems"]):
        blocks.append(section("\n".join(f"- {p}." for p in problems)))
    if options := json.loads(c["date_options"]):
        blocks.append(section("It could be " + " or ".join(full(d) for d in options) + "."))

    ident, seen = str(c["id"]), f"{c['id']}:{version(c)}"
    if c["status"] == "ready":
        blocks.append({"type": "divider"})
        blocks.append(section("If you approve:\n" + pod_lines(preview(state, c))))
        blocks.append({"type": "actions", "elements": [
            button("Approve", APPROVE, seen, "primary"), button("Reject", REJECT, ident, "danger"),
            button("Correct it", CORRECT, ident)]})
    elif c["status"] == "needs_review":
        fix = [button("Correct it", CORRECT, ident, "primary")] if orders_from(state, c["sender"]) else []
        blocks.append({"type": "actions", "elements": [*fix, button("Reject", REJECT, ident, "danger")]})
    elif c["status"] == "blocked":
        blocks.append(section("Nobody can approve this. If it looks like fraud, tell your security team."))
    elif c["status"] == "rejected":
        blocks.append(section(f"Rejected by {c['decided_by']}. The plan didn't change."))
    else:
        blocks.append({"type": "divider"})
        blocks.append(section(pod_lines(json.loads(c["effect"]))))
        blocks.append(section(f"Approved by {c['decided_by']}."))
        if ticket and ticket["status"] == "created":
            key = ticket["jira_key"]
            blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": f"Jira ticket <{ticket_link}|{key}>"}]}
                          if ticket_link else small(f"Jira ticket {key}"))
        elif ticket and ticket["status"] == "failed":
            blocks.append(small("The approval is saved. Jira didn't take the ticket yet, so RackReady will keep trying."))
        else:
            blocks.append(small("Creating the Jira ticket." if jira_on else "The approval is saved. Jira isn't connected, so the ticket is waiting."))
    return title, blocks


def notice(c: sqlite3.Row, cluster: str) -> tuple[str, list[dict]]:
    """For the TPM, when an approved change makes a cluster later."""
    later = makes_later(json.loads(c["effect"]))
    title = f"{cluster} will go live later"
    return title, [{"type": "header", "text": plain(title, 150)},
                   section("\n".join(f"{p['pod']}: was {full(p['before'])}, now {full(p['after'])}. "
                                     f"That is {days(p['late_after'])} after its target." for p in later)),
                   small(f"{c['po_number']} moved to {full(c['proposed_date'])}. Approved by {c['decided_by']}.")]


def correct_form(state: State, c: sqlite3.Row) -> dict:
    orders = orders_from(state, c["sender"])
    choice = lambda po: {"text": plain(po, 75), "value": po}
    order = {"type": "static_select", "action_id": "po", "options": [choice(p) for p in orders]}
    if c["po_number"] in orders:
        order["initial_option"] = choice(c["po_number"])
    when = {"type": "datepicker", "action_id": "date"}
    if c["proposed_date"]:
        when["initial_date"] = c["proposed_date"]
    amount = {"type": "number_input", "action_id": "qty", "is_decimal_allowed": False, "min_value": "1"}
    if c["qty"]:
        amount["initial_value"] = str(c["qty"])
    blocks = [{"type": "rich_text", "elements": [{"type": "rich_text_quote", "elements": [
        {"type": "text", "text": " ".join(c["quote"].split())[:2900] or "(no quote)"}]}]}]
    if problems := json.loads(c["problems"]):
        blocks.append(section("\n".join(f"- {p}." for p in problems)))
    if options := json.loads(c["date_options"]):
        blocks.append(section("It could be " + " or ".join(full(d) for d in options) + "."))
    return {"type": "modal", "callback_id": CORRECT_FORM, "private_metadata": str(c["id"]),
            "title": plain("Correct the change", 24), "submit": plain("Save", 24), "close": plain("Cancel", 24),
            "blocks": [*blocks,
                       {"type": "input", "block_id": "po", "label": plain("Order"), "element": order},
                       {"type": "input", "block_id": "date", "label": plain("New arrival date"), "element": when},
                       {"type": "input", "block_id": "qty", "optional": True, "label": plain("How many units"),
                        "hint": plain("Leave this empty if the whole order moves."), "element": amount}]}
