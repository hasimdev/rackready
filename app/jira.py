"""One Jira ticket for each approved change, even if Jira is down or a reply gets lost."""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import date

import httpx

from . import db
from .wording import day, days, money

FIRST_WAIT, LONGEST_WAIT = 60, 3600   # seconds between tries. Jira's search can take a few seconds to show a new ticket.


class JiraError(Exception):
    pass


class JiraDown(JiraError):
    """Jira is unreachable or busy. Nothing is wrong with the settings, so trying again later should work."""


class Jira:
    """Jira Cloud, REST API version 3, signed in with an API token."""

    def __init__(self, base_url: str, email: str, token: str, project: str, issue_type: str = "Task", transport=None):
        if not base_url.startswith("https://"):
            raise JiraError("JIRA_BASE_URL has to start with https://")
        self.base_url, self.project, self.issue_type = base_url.rstrip("/"), project, issue_type
        self._http = httpx.Client(base_url=self.base_url, auth=(email, token), timeout=15, transport=transport)

    def _call(self, method: str, path: str, **kwargs) -> dict:
        try:
            reply = self._http.request(method, f"/rest/api/3/{path}", **kwargs)
        except httpx.HTTPError as e:
            raise JiraDown(f"Couldn't reach Jira ({type(e).__name__})") from e
        if reply.is_error:
            busy = reply.status_code == 429 or reply.status_code >= 500
            raise (JiraDown if busy else JiraError)(_explain(reply))
        try:
            return reply.json()
        except ValueError as e:
            raise JiraError("Jira's reply wasn't readable") from e

    def check(self) -> str:
        """The project's name, if the sign-in and the project key are right."""
        return self._call("GET", f"project/{self.project}")["name"]

    def find(self, label: str) -> str | None:
        found = self._call("POST", "search/jql", json={
            "jql": f'project = "{self.project}" AND labels = "{label}"', "maxResults": 1, "fields": ["summary"]})
        return found["issues"][0]["key"] if found.get("issues") else None

    def create(self, summary: str, paragraphs: list[str], label: str, parent: str | None = None,
               issue_type: str | None = None) -> str:
        fields = {"project": {"key": self.project}, "issuetype": {"name": issue_type or self.issue_type},
                  "summary": summary[:250], "labels": ["rackready", label],
                  "description": {"type": "doc", "version": 1, "content": [
                      {"type": "paragraph", "content": [{"type": "text", "text": p}]} for p in paragraphs if p]}}
        if parent:
            fields["parent"] = {"key": parent}
        return self._call("POST", "issue", json={"fields": fields})["key"]

    def link(self, key: str) -> str:
        return f"{self.base_url}/browse/{key}"


def _explain(reply: httpx.Response) -> str:
    try:
        body = reply.json()
        details = [*body.get("errorMessages", []), *(f"{k}: {v}" for k, v in (body.get("errors") or {}).items())]
    except (ValueError, AttributeError):
        details = []
    hint = {401: "check JIRA_EMAIL and JIRA_API_TOKEN", 403: "this account may not create tickets here",
            404: "check JIRA_PROJECT_KEY"}.get(reply.status_code)
    return f"Jira said no ({reply.status_code})" + "".join(f": {x}" for x in ["; ".join(details)[:300] or hint] if x)


def describe(con: sqlite3.Connection, change_id: int) -> tuple[str, list[str], sqlite3.Row]:
    """Title, paragraphs and cluster for a ticket. The quote is marked as the supplier's words."""
    c = con.execute("SELECT c.*, e.sender, e.sent_date, e.subject FROM changes c JOIN emails e ON e.id = c.email_id "
                    "WHERE c.id = ?", (change_id,)).fetchone()
    line = con.execute("SELECT l.*, p.name AS part, k.name AS cluster, k.jira_epic, sum(l.qty) AS ordered FROM order_lines l "
                       "JOIN parts p ON p.id = l.part_id JOIN clusters k ON k.id = l.cluster_id WHERE l.po_number = ?",
                       (c["po_number"],)).fetchone()
    new = date.fromisoformat(c["proposed_date"])
    effect = json.loads(c["effect"])
    moves = [f"{p['pod']} goes live {day(date.fromisoformat(p['after'])) if p['after'] else 'on an unknown date'} instead of "
             f"{day(date.fromisoformat(p['before'])) if p['before'] else 'an unknown date'}"
             + (f", {days(p['late_after'])} late" if p["late_after"] else "") + "." for p in effect["pods"]]
    change = effect["cost_after"] - effect["cost_before"]
    return (f"{c['po_number']}: {c['qty'] or line['ordered']:,} x {line['part']} for {line['cluster']} now due {day(new)} {new.year}",
            [" ".join(moves) or "No go-live date moves.",
             f"The delay cost goes {'up' if change > 0 else 'down'} by {money(abs(change))}." if round(change) else "",
             f"Supplier's words: \"{' '.join(c['quote'].split())}\"",
             f"From {c['sender']} on {c['sent_date']}. Approved by {c['decided_by']}. Made-up data from RackReady."], line)


def _epic(con: sqlite3.Connection, jira: Jira, line: sqlite3.Row) -> str:
    """The cluster's epic. Found by its label or created the first time it's needed."""
    if line["jira_epic"]:
        return line["jira_epic"]
    label = f"rackready-epic-{line['cluster_id'].lower()}"
    key = jira.find(label) or jira.create(f"{line['cluster']} cluster go-live", ["Date changes for this cluster, from RackReady."],
                                          label, issue_type="Epic")
    with con:
        con.execute("UPDATE clusters SET jira_epic = ? WHERE id = ?", (key, line["cluster_id"]))
    return key


def work_tickets(con: sqlite3.Connection, jira: Jira, now: float | None = None) -> int:
    """Try every ticket that is due. Returns how many were created or found."""
    now, done = time.time() if now is None else now, 0
    due = con.execute("SELECT * FROM tickets WHERE status <> 'created' AND next_try <= ? ORDER BY change_id", (now,)).fetchall()
    for t in due:
        wait = min(FIRST_WAIT * 2 ** t["attempts"], LONGEST_WAIT)
        with con:  # claim it before calling Jira. If we crash after this, the next try looks for the label first.
            claimed = con.execute("UPDATE tickets SET attempts = attempts + 1, next_try = ? WHERE change_id = ? AND attempts = ? "
                                  "AND status <> 'created'", (now + wait, t["change_id"], t["attempts"])).rowcount
        if not claimed:
            continue
        try:
            summary, paragraphs, line = describe(con, t["change_id"])
            key = jira.find(t["label"]) if t["attempts"] else None
            key = key or jira.create(summary, paragraphs, t["label"], _epic(con, jira, line))
        except JiraError as e:
            with con:
                con.execute("UPDATE tickets SET status = 'failed', last_error = ? WHERE change_id = ?", (str(e), t["change_id"]))
                db.record(con, "system", "ticket failed", {"change": t["change_id"], "error": str(e)})
            continue
        with con:
            con.execute("UPDATE tickets SET status = 'created', jira_key = ?, last_error = NULL WHERE change_id = ?",
                        (key, t["change_id"]))
            db.record(con, "system", "ticket created", {"change": t["change_id"], "ticket": key})
        done += 1
    return done
