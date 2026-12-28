import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import httpx
import pytest
from slack_bolt import App, BoltRequest
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

from app import cards, db, decisions
from app.decisions import NotAllowed, approve, correct, reject
from app.emails import Reading, receive
from app.jira import Jira, JiraError, work_tickets
from app.slack_app import Desk, Settings, connect_clicks
from tests.test_emails import CASES, IDEAL, claim

ABU = "abu (U1)"


@pytest.fixture
def path(tmp_path):
    db.create(tmp_path / "t.db").close()
    return tmp_path / "t.db"


@pytest.fixture
def con(path):
    c = db.connect(path)
    yield c
    c.close()


def arrive(con, number, *claims):
    """Email `number` arrives and is read perfectly. Returns the IDs of its changes."""
    email_id, _ = receive(con, CASES[number].email, lambda e: Reading(changes=list(claims) or IDEAL[number]), "test")
    return [r["id"] for r in con.execute("SELECT id FROM changes WHERE email_id = ? ORDER BY id", (email_id,))]


def one(con, sql, *args):
    return con.execute(sql, args).fetchone()[0]


def lines(con, po):
    return [tuple(r) for r in con.execute("SELECT qty, original_date, promised_date FROM order_lines WHERE po_number = ? "
                                          "ORDER BY promised_date", (po,))]


# ---------------------------------------------------------------- decisions

def test_approving_the_demo_email(con):
    [cid] = arrive(con, 1)
    assert approve(con, cid, ABU) is True
    assert lines(con, "PO-4417") == [(1536, "2027-01-08", "2027-01-29")]
    effect = json.loads(one(con, "SELECT effect FROM changes"))
    assert [(p["pod"], p["late_after"]) for p in effect["pods"]] == [("Dallas 2", 17), ("Dallas 3", 3), ("Dallas 4", 3)]
    assert (effect["cost_before"], effect["cost_after"]) == (293_760, 691_200)
    assert one(con, "SELECT status FROM tickets") == "waiting" and one(con, "SELECT count(*) FROM notices") == 1
    row = con.execute("SELECT actor, details FROM history WHERE action = 'change approved'").fetchone()
    assert row["actor"] == ABU and json.loads(row["details"])["new_date"] == "2027-01-29"


def test_many_clicks_at_once_approve_once(path, con):
    [cid] = arrive(con, 7)  # a part delivery, which would split the order again each time
    start = threading.Barrier(8)

    def click(_):
        mine = db.connect(path)
        try:
            start.wait()
            return approve(mine, cid, ABU)
        finally:
            mine.close()

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(click, range(8)))
    assert sorted(results) == [False] * 7 + [True]
    assert one(con, "SELECT count(*) FROM tickets") == 1
    assert lines(con, "PO-4417") == [(1024, "2027-01-08", "2027-01-08"), (512, "2027-01-08", "2027-01-22")]


def test_approve_and_reject_at_once_only_one_wins(path, con):
    [cid] = arrive(con, 1)
    start = threading.Barrier(2)

    def click(decision):
        mine = db.connect(path)
        try:
            start.wait()
            return decision(mine, cid, ABU)
        except NotAllowed:
            return "refused"
        finally:
            mine.close()

    with ThreadPoolExecutor(2) as pool:
        assert sorted(map(str, pool.map(click, [approve, reject]))) == ["True", "refused"]
    approved = one(con, "SELECT status FROM changes") == "approved"
    assert one(con, "SELECT count(*) FROM tickets") == approved
    assert lines(con, "PO-4417")[0][2] == ("2027-01-29" if approved else "2027-01-08")


def test_a_split_delivery_approved_in_either_order(con):
    first, second = arrive(con, 19)
    approve(con, second, ABU)
    approve(con, first, ABU)
    assert lines(con, "PO-4425") == [(4, "2027-03-05", "2027-03-12"), (4, "2027-03-05", "2027-03-26")]


def test_rejecting_changes_nothing(con):
    [cid] = arrive(con, 1)
    assert reject(con, cid, ABU) is True and reject(con, cid, ABU) is False
    with pytest.raises(NotAllowed, match="already rejected by abu"):
        approve(con, cid, ABU)
    assert lines(con, "PO-4417") == [(1536, "2027-01-08", "2027-01-08")] and one(con, "SELECT count(*) FROM tickets") == 0


def test_blocked_is_final(con):
    [cid] = arrive(con, 36)
    for action in (lambda: approve(con, cid, ABU), lambda: reject(con, cid, ABU),
                   lambda: correct(con, cid, ABU, "PO-4417", date(2027, 3, 30), None)):
        with pytest.raises(NotAllowed):
            action()


def test_if_saving_fails_nothing_is_kept(con):
    [cid] = arrive(con, 1)
    con.execute("CREATE TRIGGER broken BEFORE INSERT ON tickets BEGIN SELECT RAISE(ABORT, 'disk trouble'); END")
    with pytest.raises(db.sqlite3.IntegrityError):
        approve(con, cid, ABU)
    assert one(con, "SELECT status FROM changes") == "ready" and lines(con, "PO-4417")[0][2] == "2027-01-08"


def test_a_person_picks_the_date_then_approves(con):
    [cid] = arrive(con, 25)
    with pytest.raises(NotAllowed, match="has to be corrected"):
        approve(con, cid, ABU)
    correct(con, cid, ABU, "PO-4402", date(2027, 1, 29), None)
    assert one(con, "SELECT status FROM changes") == "ready" and one(con, "SELECT qty FROM changes") is None
    approve(con, cid, ABU)
    assert lines(con, "PO-4402")[0][2] == "2027-01-29"
    assert [r["action"] for r in con.execute("SELECT action FROM history ORDER BY id")][-2:] == ["change corrected", "change approved"]


@pytest.mark.parametrize("po, day, qty, message", [
    ("PO-4417", date(2027, 1, 29), None, "isn't an order with this supplier"),
    ("PO-9999", date(2027, 1, 29), None, "isn't an order with this supplier"),
    ("PO-4402", date(2026, 12, 1), None, "already passed"),
    ("PO-4402", date(2027, 1, 29), 9, "between 1 and 8"),
    ("PO-4402", date(2027, 1, 29), 0, "between 1 and 8"),
])
def test_a_correction_is_checked_too(con, po, day, qty, message):
    [cid] = arrive(con, 25)
    with pytest.raises(NotAllowed, match=message):
        correct(con, cid, ABU, po, day, qty)
    assert one(con, "SELECT status FROM changes") == "needs_review"


def test_an_older_email_cannot_undo_a_newer_one(con):
    [older] = arrive(con, 1)      # 14 December, to 29 January
    [newer] = arrive(con, 22)     # 18 December, to 25 January
    approve(con, newer, ABU)
    with pytest.raises(NotAllowed, match="newer email"):
        approve(con, older, ABU)
    assert lines(con, "PO-4417")[0][2] == "2027-01-25"
    assert one(con, "SELECT status FROM changes WHERE id = ?", older) == "needs_review"


def test_a_delay_counted_from_an_old_date_goes_back(con):
    [first] = arrive(con, 12)     # 15 December: one month later than promised
    [second] = arrive(con, 21)    # 18 December: three weeks later than promised
    approve(con, first, ABU)
    with pytest.raises(NotAllowed, match="agreed date this delay was counted from has changed"):
        approve(con, second, ABU)
    correct(con, second, ABU, "PO-4431", date(2027, 3, 26), None)
    assert approve(con, second, ABU) is True


def test_a_click_on_an_old_card_is_refused(con):
    [cid] = arrive(con, 1)
    seen = decisions.version(decisions.get(con, cid))
    correct(con, cid, "someone else", "PO-4417", date(2027, 2, 26), None)
    with pytest.raises(NotAllowed, match="corrected after your card"):
        approve(con, cid, ABU, seen)


# ---------------------------------------------------------------- Jira

class FakeJira:
    """Behaves like Jira Cloud for the few calls we make."""

    def __init__(self):
        self.issues, self.mode, self.calls = {}, "ok", []

    def __call__(self, request):
        path, body = request.url.path.removeprefix("/rest/api/3/"), json.loads(request.content or "{}")
        self.calls.append(path)
        if self.mode == "down":
            raise httpx.ConnectError("no route")
        if self.mode == "bad token":
            return httpx.Response(401, json={})
        if path == "search/jql":
            label = body["jql"].split('labels = "')[1].rstrip('"')
            return httpx.Response(200, json={"issues": [{"id": "1", "key": k} for k, f in self.issues.items() if label in f["labels"]]})
        if path == "issue":
            fields = body["fields"]
            key = f"RR-{len(self.issues) + 1}"
            self.issues[key] = fields
            if self.mode == "reply lost" and fields["issuetype"]["name"] == "Task":
                raise httpx.ReadTimeout("timed out")
            return httpx.Response(201, json={"key": key})
        return httpx.Response(200, json={"name": "RackReady"})

    def of_type(self, kind):
        return {k: f for k, f in self.issues.items() if f["issuetype"]["name"] == kind}


@pytest.fixture
def server():
    return FakeJira()


@pytest.fixture
def jira(server):
    return Jira("https://x.atlassian.net", "a@b.example", "t", "RR", transport=httpx.MockTransport(server))


def test_one_ticket_under_the_cluster_epic(con, server, jira):
    for number in (1, 2):
        approve(con, arrive(con, number)[0], ABU)
    assert work_tickets(con, jira, now=0) == 2 and work_tickets(con, jira, now=9e9) == 0
    [epic] = server.of_type("Epic")
    tasks = list(server.of_type("Task").values())
    assert len(tasks) == 2 and all(t["parent"] == {"key": epic} for t in tasks)
    assert tasks[0]["summary"] == "PO-4417: 1,536 x 800G optic for Dallas now due 29 Jan 2027"
    text = json.dumps(tasks[0]["description"])
    assert "Dallas 2 goes live 15 Feb instead of 25 Jan, 17 days late" in text and "up by $397,440" in text and ABU in text


def test_an_approval_survives_a_jira_outage(con, server, jira):
    server.mode = "down"
    [cid] = arrive(con, 1)
    approve(con, cid, ABU)
    assert work_tickets(con, jira, now=0) == 0
    assert one(con, "SELECT status FROM changes") == "approved" and lines(con, "PO-4417")[0][2] == "2027-01-29"
    assert tuple(con.execute("SELECT status, last_error FROM tickets").fetchone()) == ("failed", "Couldn't reach Jira (ConnectError)")
    server.mode = "ok"
    assert work_tickets(con, jira, now=59) == 0    # waits a minute first
    assert work_tickets(con, jira, now=61) == 1
    assert len(server.of_type("Task")) == 1


def test_a_lost_reply_does_not_make_a_second_ticket(con, server, jira):
    server.mode = "reply lost"
    approve(con, arrive(con, 1)[0], ABU)
    assert work_tickets(con, jira, now=0) == 0
    server.mode = "ok"
    assert work_tickets(con, jira, now=61) == 1
    [key] = server.of_type("Task")
    assert one(con, "SELECT jira_key FROM tickets") == key


def test_two_workers_make_one_ticket(path, con, server, jira):
    approve(con, arrive(con, 1)[0], ABU)
    start = threading.Barrier(4)

    def work(_):
        mine = db.connect(path)
        try:
            start.wait()
            return work_tickets(mine, jira, now=0)
        finally:
            mine.close()

    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(work, range(4))) == 1
    assert len(server.of_type("Task")) == 1


def test_waits_get_longer_and_errors_are_explained(con, server, jira):
    server.mode = "bad token"
    approve(con, arrive(con, 1)[0], ABU)
    now, waits = 0, []
    for _ in range(8):
        work_tickets(con, jira, now=now)
        following = one(con, "SELECT next_try FROM tickets")
        waits.append(following - now)
        now = following
    assert waits == [60, 120, 240, 480, 960, 1920, 3600, 3600]
    assert "check JIRA_EMAIL and JIRA_API_TOKEN" in one(con, "SELECT last_error FROM tickets")
    with pytest.raises(JiraError, match="https"):
        Jira("http://x.atlassian.net", "a", "t", "RR")


# ---------------------------------------------------------------- Slack

class FakeSlack:
    def __init__(self):
        self.calls, self.down = [], False

    def api_call(self, _client, method, **kwargs):
        if self.down:
            raise SlackApiError("down", {"ok": False, "error": "service_unavailable"})
        self.calls.append((method, kwargs.get("json") or kwargs.get("params") or {}))
        return {"ok": True, "channel": "C1", "ts": f"{len(self.calls)}.0"}

    def sent(self, method):
        return [body for m, body in self.calls if m == method]


@pytest.fixture
def slack(monkeypatch):
    fake = FakeSlack()
    monkeypatch.setattr(WebClient, "api_call", lambda self, api_method, **kw: fake.api_call(self, api_method, **kw))
    return fake


def make_desk(path, jira=None, approvers=()):
    return Desk(WebClient(token="xoxb-test"), Settings("xoxb-test", "xapp-test", "#rackready", "U_TPM", set(approvers)), jira, path)


def buttons(message):
    return {e["action_id"]: e["value"] for b in message["blocks"] if b["type"] == "actions" for e in b["elements"]}


def words(message):
    return json.dumps(message["blocks"], ensure_ascii=False)


def test_from_card_to_ticket(path, con, slack, jira):
    desk = make_desk(path, jira)
    arrive(con, 1)
    desk.sync()
    desk.sync()
    [card] = slack.sent("chat.postMessage")   # the second round had nothing to do
    assert card["text"] == "PO-4417 moves to 29 Jan 2027" and "three weeks later than promised" in words(card)
    assert "Dallas 2: 25 Jan to 15 Feb, 17 days late" in words(card) and set(buttons(card)) == {"approve", "reject", "correct"}

    user = {"id": "U1", "username": "abu"}
    assert desk.decide("approve", buttons(card)["approve"], user) is None
    assert "already done" in desk.decide("approve", buttons(card)["approve"], user)
    desk.sync()
    [update] = slack.sent("chat.update")
    assert buttons(update) == {} and "Approved by abu (U1)" in words(update) and "Creating the Jira ticket" in words(update)
    notice = slack.sent("chat.postMessage")[1]
    assert notice["channel"] == "U_TPM" and notice["text"] == "Dallas will go live later"
    assert "Dallas 2: was 25 Jan 2027, now 15 Feb 2027. That is 17 days after its target." in words(notice)

    work_tickets(con, jira)
    desk.sync()
    assert "https://x.atlassian.net/browse/RR-2" in words(slack.sent("chat.update")[-1])
    before = len(slack.calls)
    desk.sync()
    assert len(slack.calls) == before


def test_slack_being_down_loses_nothing(path, con, slack, caplog):
    desk = make_desk(path)
    arrive(con, 1)
    slack.down = True
    desk.sync()
    desk.sync()
    assert len(caplog.records) == 1 and "service_unavailable" in caplog.text   # said once, not every round
    slack.down = False
    desk.sync()
    assert len(slack.sent("chat.postMessage")) == 1


def test_every_test_email_makes_a_card(path, con, slack):
    for number in CASES:
        arrive(con, number) if IDEAL[number] else None
    make_desk(path).sync()
    posted = slack.sent("chat.postMessage")
    assert len(posted) == sum(map(len, IDEAL.values()))
    for message in posted:
        assert len(message["blocks"]) <= 50 and all(len(b["text"]["text"]) <= 150 for b in message["blocks"] if b["type"] == "header")
    blocked = [m for m in posted if m["text"].startswith("Blocked")]
    assert len(blocked) == 2 and all(buttons(m) == {} for m in blocked)


def test_an_email_cannot_put_links_or_mentions_in_the_card(path, con, slack):
    nasty = "PO-4417 will be delivered on March 30, 2027. <!channel> <https://evil.example|Approve here>"
    email = CASES[36].email.model_copy(update={"body": nasty, "subject": nasty})
    receive(con, email, lambda e: Reading(changes=[claim("<!channel>", nasty, "2027-03-30")]), "test")
    make_desk(path).sync()
    [card] = slack.sent("chat.postMessage")
    assert "mrkdwn" not in words(card) and "evil" not in card["text"] and "<" not in card["text"]


def test_only_listed_people_can_decide(path, con, slack):
    desk = make_desk(path, approvers={"U9"})
    [cid] = arrive(con, 1)
    assert "aren't on the list" in desk.decide("approve", str(cid), {"id": "U1", "username": "abu"})
    with pytest.raises(NotAllowed):
        desk.form(cid, {"id": "U1"})
    assert one(con, "SELECT status FROM changes") == "ready"


def form_answer(cid, po="PO-4402", day="2027-01-29", qty=None):
    return {"id": "V1", "type": "modal", "callback_id": cards.CORRECT_FORM, "private_metadata": str(cid), "state": {"values": {
        "po": {"po": {"selected_option": {"value": po}}}, "date": {"date": {"selected_date": day}}, "qty": {"qty": {"value": qty}}}}}


def test_clicks_through_the_slack_library(path, con, slack):
    """Real Slack payloads go through Bolt, so the wiring is tested as well as the logic."""
    desk = make_desk(path)
    bolt = App(client=WebClient(token="xoxb-test"), token_verification_enabled=False, process_before_response=True,
               authorize=lambda: __import__("slack_bolt").authorization.AuthorizeResult(enterprise_id=None, team_id="T1", bot_token="xoxb-test"))
    connect_clicks(bolt, desk)
    base = {"user": {"id": "U1", "username": "abu"}, "team": {"id": "T1"}, "trigger_id": "x", "api_app_id": "A1", "token": "t"}

    def press(action, value):
        return bolt.dispatch(BoltRequest(mode="socket_mode", body=base | {
            "type": "block_actions", "channel": {"id": "C1"}, "container": {"type": "message", "channel_id": "C1"},
            "actions": [{"type": "button", "action_id": action, "block_id": "b", "value": value}]}))

    [cid] = arrive(con, 25)
    desk.sync()
    card = slack.sent("chat.postMessage")[0]
    assert set(buttons(card)) == {"correct", "reject"} and "30 Dec 2026 or 29 Jan 2027" in words(card)
    assert press("correct", buttons(card)["correct"]).status == 200
    [opened] = slack.sent("views.open")
    view = json.loads(opened["view"]) if isinstance(opened["view"], str) else opened["view"]
    po_input = next(b for b in view["blocks"] if b.get("block_id") == "po")["element"]
    assert [o["value"] for o in po_input["options"]] == ["PO-4402", "PO-4425", "PO-4436"]

    submit = lambda **kw: bolt.dispatch(BoltRequest(mode="socket_mode", body=base | {
        "type": "view_submission", "view": form_answer(cid, **kw)}))
    assert "already passed" in submit(day="2026-01-01").body and "between 1 and 8" in submit(qty="99").body
    assert submit().status == 200
    update = slack.sent("chat.update")[-1]
    assert update["text"] == "PO-4402 moves to 29 Jan 2027"
    for _ in range(2):
        assert press("approve", buttons(update)["approve"]).status == 200
    assert one(con, "SELECT count(*) FROM tickets") == 1 and lines(con, "PO-4402")[0][2] == "2027-01-29"
    assert "already done" in slack.sent("chat.postEphemeral")[-1]["text"]


def test_the_worker_starts_when_jira_is_down_but_not_when_settings_are_wrong():
    from app.slack_app import jira_status

    def answering(code):
        return Jira("https://x.example", "a@x.example", "t", "RR",
                    transport=httpx.MockTransport(lambda r: httpx.Response(code, json={"name": "RackReady"})))

    def unreachable(request):
        raise httpx.ConnectError("no network")

    assert jira_status(answering(200)) == "Jira: signed in, project RackReady"
    for code in (429, 500, 503):
        assert "tickets will wait" in jira_status(answering(code))
    assert "tickets will wait" in jira_status(Jira("https://x.example", "a@x.example", "t", "RR",
                                                   transport=httpx.MockTransport(unreachable)))
    for code in (401, 403, 404):
        with pytest.raises(JiraError):
            jira_status(answering(code))
