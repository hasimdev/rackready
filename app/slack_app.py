"""The worker that connects RackReady to Slack and Jira.

    python -m app.slack_app --check     test the sign-ins without posting anything
    python -m app.slack_app             run it. Stop with Ctrl+C.

It compares the database with what is on Slack every two seconds and posts or updates whatever is different.
Decisions live in the database, so it can be stopped and started at any time.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
import threading
from dataclasses import dataclass
from datetime import date

import httpx
from dotenv import load_dotenv
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from slack_sdk.errors import SlackClientError

from . import cards, db, decisions
from .decisions import NotAllowed
from .jira import Jira, JiraDown, JiraError, work_tickets

log = logging.getLogger("rackready")
SLACK_TROUBLE = (SlackClientError, OSError, httpx.HTTPError)


@dataclass
class Settings:
    bot_token: str
    app_token: str
    channel: str
    tpm: str                  # a channel or a person's ID. The same channel if empty.
    approvers: set[str]       # Slack user IDs. Anyone in the channel if empty.

    @classmethod
    def load(cls) -> Settings:
        get = lambda k: os.environ.get(k, "").strip()
        if missing := [k for k in ("SLACK_BOT_TOKEN", "SLACK_APP_TOKEN", "SLACK_CHANNEL") if not get(k)]:
            raise SystemExit(f"Missing from the .env file: {', '.join(missing)}. The steps are in docs/07-approvals.md.")
        return cls(get("SLACK_BOT_TOKEN"), get("SLACK_APP_TOKEN"), get("SLACK_CHANNEL"), get("SLACK_TPM") or get("SLACK_CHANNEL"),
                   {u.strip() for u in get("SLACK_APPROVERS").split(",") if u.strip()})


def load_jira() -> Jira | None:
    values = {k: os.environ.get(f"JIRA_{k}", "").strip() for k in ("BASE_URL", "EMAIL", "API_TOKEN", "PROJECT_KEY")}
    if not any(values.values()):
        return None
    if missing := [f"JIRA_{k}" for k, v in values.items() if not v]:
        raise SystemExit(f"Missing from the .env file: {', '.join(missing)}")
    return Jira(values["BASE_URL"], values["EMAIL"], values["API_TOKEN"], values["PROJECT_KEY"],
                os.environ.get("JIRA_ISSUE_TYPE", "").strip() or "Task")


def jira_status(jira: Jira | None) -> str:
    """One line for the start-up check. Wrong settings raise JiraError. An outage doesn't, because tickets can wait."""
    if not jira:
        return "Jira: not set up, so tickets will wait"
    try:
        return f"Jira: signed in, project {jira.check()}"
    except JiraDown as e:
        return f"Jira: not available right now, so tickets will wait. {e}"


def explain_slack(e: Exception) -> str:
    reply = getattr(e, "response", None)
    code = reply.get("error") if reply is not None and hasattr(reply, "get") else None
    return {"channel_not_found": "There is no public channel with the name in SLACK_CHANNEL (or SLACK_TPM).",
            "not_in_channel": "Invite the app to the channel first.",
            "invalid_auth": "The bot token isn't valid."}.get(code, f"{code or e}.")


class Desk:
    """Keeps Slack matching the database."""

    def __init__(self, client, settings: Settings, jira: Jira | None, path=None):
        self.client, self.settings, self.jira, self.path = client, settings, jira, path or db.DEFAULT_DB
        self._trouble: dict[int, str] = {}  # last problem logged for each change, so it isn't repeated every round
        self._lock = threading.Lock()  # a click and the timer must not both post the same card

    def open(self):
        return db.connect(self.path)

    def sync(self) -> None:
        with self._lock:
            con = self.open()
            try:
                state = db.load_state(con)
                for row in con.execute("SELECT id FROM changes ORDER BY id").fetchall():
                    self._one(con, state, row["id"], self._card)
                for row in con.execute("SELECT change_id AS id FROM notices WHERE sent_at IS NULL ORDER BY change_id").fetchall():
                    self._one(con, state, row["id"], self._notice)
            finally:
                con.close()

    def _one(self, con, state, change_id: int, send) -> None:
        """Trouble with one message must not hold up the others. It stays different, so the next round tries it again."""
        try:
            send(con, state, decisions.get(con, change_id))
            self._trouble.pop(change_id, None)
        except SLACK_TROUBLE as e:
            text = explain_slack(e)
            if self._trouble.get(change_id) != text:
                log.warning("Slack didn't take the message for change %s. %s It will keep trying.", change_id, text)
            self._trouble[change_id] = text

    def _card(self, con, state, c) -> None:
        ticket = con.execute("SELECT * FROM tickets WHERE change_id = ?", (c["id"],)).fetchone()
        link = self.jira.link(ticket["jira_key"]) if self.jira and ticket and ticket["jira_key"] else None
        text, blocks = cards.card(state, c, ticket, link, jira_on=self.jira is not None)
        shown = hashlib.sha256(json.dumps([text, blocks]).encode()).hexdigest()
        posted = con.execute("SELECT * FROM slack_cards WHERE change_id = ?", (c["id"],)).fetchone()
        if posted is None:
            reply = self.client.chat_postMessage(channel=self.settings.channel, text=text, blocks=blocks,
                                                 unfurl_links=False, unfurl_media=False)
            with con:
                con.execute("INSERT INTO slack_cards VALUES (?, ?, ?, ?)", (c["id"], reply["channel"], reply["ts"], shown))
        elif posted["shown"] != shown:
            self.client.chat_update(channel=posted["channel"], ts=posted["ts"], text=text, blocks=blocks)
            with con:
                con.execute("UPDATE slack_cards SET shown = ? WHERE change_id = ?", (shown, c["id"]))

    def _notice(self, con, state, c) -> None:
        site = next(l.site for l in state.lines if l.po == c["po_number"])
        text, blocks = cards.notice(c, state.clusters[site].name)
        self.client.chat_postMessage(channel=self.settings.tpm, text=text, blocks=blocks, unfurl_links=False, unfurl_media=False)
        with con:
            con.execute("UPDATE notices SET sent_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE change_id = ?", (c["id"],))

    # ------------------------------------------------------------ clicks

    def who(self, user: dict) -> str:
        if self.settings.approvers and user["id"] not in self.settings.approvers:
            raise NotAllowed("You aren't on the list of people who can decide this.")
        return f"{user.get('name') or user.get('username') or 'someone'} ({user['id']})"

    def decide(self, action: str, value: str, user: dict) -> str | None:
        """Returns a note for the person who clicked, if there is something to explain."""
        con = self.open()
        try:
            who = self.who(user)
            change_id, _, seen = value.partition(":")
            if action == cards.APPROVE:
                changed = decisions.approve(con, int(change_id), who, seen)
            else:
                changed = decisions.reject(con, int(change_id), who)
            return None if changed else "That was already done, so nothing changed."
        except NotAllowed as e:
            return str(e)
        finally:
            con.close()

    def form(self, change_id: int, user: dict) -> dict:
        con = self.open()
        try:
            self.who(user)
            c = decisions.get(con, change_id)
            if c["status"] not in ("ready", "needs_review"):
                raise NotAllowed("This was already decided.")
            return cards.correct_form(db.load_state(con), c)
        finally:
            con.close()

    def save_form(self, view: dict, user: dict) -> dict[str, str]:
        """Returns the problems to show on the form, or nothing if it was saved."""
        values = view["state"]["values"]
        con = self.open()
        try:
            qty = values["qty"]["qty"].get("value")
            decisions.correct(con, int(view["private_metadata"]), self.who(user), values["po"]["po"]["selected_option"]["value"],
                              date.fromisoformat(values["date"]["date"]["selected_date"]), int(qty) if qty else None)
            return {}
        except NotAllowed as e:
            text = str(e)
            return {"qty" if "quantity" in text else "po" if "order with this supplier" in text else "date": text}
        finally:
            con.close()


def connect_clicks(bolt: App, desk: Desk) -> None:
    def explain(client, body, text):
        client.chat_postEphemeral(channel=body["channel"]["id"], user=body["user"]["id"], text=text)

    def decide(ack, body, client):
        ack()  # Slack wants an answer within 3 seconds
        action = body["actions"][0]
        note = desk.decide(action["action_id"], action["value"], body["user"])
        desk.sync()
        if note:
            explain(client, body, note)

    def open_form(ack, body, client):
        ack()
        try:
            client.views_open(trigger_id=body["trigger_id"], view=desk.form(int(body["actions"][0]["value"]), body["user"]))
        except NotAllowed as e:
            explain(client, body, str(e))

    def save_form(ack, body, view):
        if errors := desk.save_form(view, body["user"]):
            ack(response_action="errors", errors=errors)
        else:
            ack()
            desk.sync()

    bolt.action(cards.APPROVE)(decide)
    bolt.action(cards.REJECT)(decide)
    bolt.action(cards.CORRECT)(open_form)
    bolt.view(cards.CORRECT_FORM)(save_form)


def repeat(stop: threading.Event, seconds: float, name: str, job) -> None:
    while not stop.is_set():
        try:
            job()
        except Exception:  # a bad round must not stop the worker
            log.exception("%s had a problem. It will try again.", name)
        stop.wait(seconds)


def run_tickets(desk: Desk) -> None:
    con = desk.open()
    try:
        work_tickets(con, desk.jira)
    finally:
        con.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="Connect RackReady to Slack and Jira.")
    ap.add_argument("--check", action="store_true", help="test the sign-ins without posting anything")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "slack_bolt", "slack_sdk"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    load_dotenv(db.ROOT / ".env")
    try:
        settings, jira = Settings.load(), load_jira()
        bolt = App(token=settings.bot_token, token_verification_enabled=False)
        me = bolt.client.auth_test()
        print(f"Slack: signed in to {me['team']} as {me['user']}")
        bolt.client.apps_connections_open(app_token=settings.app_token)
        print("Slack: button clicks can reach this computer")
        print(jira_status(jira))
    except SLACK_TROUBLE as e:
        print(f"Slack didn't accept the sign-in: {getattr(e, 'response', {}).get('error') if getattr(e, 'response', None) else e}")
        return 1
    except JiraError as e:
        print(f"{e}")
        return 1
    if args.check:
        return 0

    if not db.DEFAULT_DB.exists():
        db.create(db.DEFAULT_DB).close()
    desk, stop = Desk(bolt.client, settings, jira), threading.Event()
    connect_clicks(bolt, desk)
    handler = SocketModeHandler(bolt, settings.app_token)
    handler.connect()
    threading.Thread(target=repeat, args=(stop, 2, "Slack", desk.sync), daemon=True).start()
    if jira:
        threading.Thread(target=repeat, args=(stop, 5, "Jira", lambda: run_tickets(desk)), daemon=True).start()
    print("Running. Press Ctrl+C to stop.")
    try:
        while True:
            stop.wait(3600)
    except KeyboardInterrupt:
        stop.set()
        handler.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
