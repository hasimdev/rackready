import json
from datetime import date

import anthropic
import httpx
import pytest

from app import db, readers
from app.emails import (BLOCKED, READY, REVIEW, Claim, Email, Reading, check, dates_in, receive, shift, two_way_dates,
                        with_change)
from app.engine import schedule
from evals.run import load_cases, passed

CASES = {c.number: c for c in load_cases()}


def claim(po, quote, day=None, shift=None, **other):
    amount, unit, start = shift or (None, None, None)
    return Claim(**dict(po_number=po, part_of_order=other.get("qty") is not None, qty=None, timing="arrival",
                        stated_date=day, shift_amount=amount, shift_unit=unit, counted_from=start, quote=quote,
                        doubt=None) | other)


# What a reader that makes no mistakes would report for each email.
IDEAL = {
    1: [claim("PO-4417", "PO-4417 will be delivered three weeks later than promised.", shift=(3, "weeks", "promised_date"))],
    2: [claim("PO-4402", "Please note that the new delivery date for PO-4402 is February 3, 2027.", "2027-02-03")],
    3: [claim("PO-4409", "The 16 switches on PO-4409 will now arrive at your Dallas site on 27 January.", "2027-01-27", qty=16, part_of_order=False)],
    4: [claim("PO-4421", "PO-4421 is going to be 10 days late.", shift=(10, "days", "promised_date"))],
    5: [claim("PO-4433", "PO-4433 will be at your Columbus dock two weeks from today.", shift=(2, "weeks", "email_date"))],
    6: [claim("PO-4425", "PO-4425 (Phoenix): new delivery date 19 March 2027.", "2027-03-19"),
        claim("PO-4436", "PO-4436 (Columbus): new delivery date 5 February 2027.", "2027-02-05")],
    7: [claim("PO-4417", "The last 512 optics on PO-4417 will arrive on January 22, 2027.", "2027-01-22", qty=512)],
    8: [claim("PO-4426", "New delivery date: 2027-03-10", "2027-03-10")],
    9: [claim("PO-4427", "PO-4427 will be delivered on March 5, 2027.", "2027-03-05")],
    10: [claim("PO-4427", "We will deliver PO-4427 one week earlier than the promised date.", shift=(-1, "weeks", "promised_date"))],
    11: [claim("PO # 4438", "the delivery for PO # 4438 moves to February 9th, 2027", "2027-02-09")],
    12: [claim("PO-4431", "Delivery will be one month later than the promised date.", shift=(1, "months", "promised_date"))],
    13: [claim("PO-4409", "PO-4409 will be 10 business days late against the agreed date.", shift=(10, "business_days", "promised_date"))],
    14: [claim("PO-4425", "PO-4425  | GPU rack | Phoenix  | 2027-03-05 | 2027-03-12", "2027-03-12")],
    15: [claim("PO-4421", "PO-4421 will arrive on February 1, 2027 because of a paint defect.", "2027-02-01")],
    16: [claim("PO-4402", "The correct delivery date for PO-4402 is February 2, 2027.", "2027-02-02")],
    17: [claim("4409", "4409 delivery now 1/28.", "2027-01-28")],
    18: [claim("PO-4438", "After discuss with factory the arrive date is changed to 2027 February 12.", "2027-02-12")],
    19: [claim("PO-4425", "4 racks on March 12, 2027", "2027-03-12", qty=4),
         claim("PO-4425", "the other 4 racks on March 26, 2027", "2027-03-26", qty=4)],
    20: [claim("PO-4426", "Der neue Liefertermin ist der 5. März 2027.", "2027-03-05")],
    21: [claim("PO-4431", "PO-4431 = 3 wks late vs promised date.", shift=(3, "weeks", "promised_date"))],
    22: [claim("PO-4417", "PO-4417 will be delivered on January 25, 2027", "2027-01-25")],
    23: [claim("PO-4438", "PO-4438 will arrive on February 4, 2027.", "2027-02-04")],
    24: [claim("PO-4417", "We're now looking at the middle of next month, I'd say.", timing="approximate")],
    25: [claim("PO-4402", "we are pushing out PO-4402 two weeks.", shift=(2, "weeks", "unclear"))],
    26: [claim("PO-4436", "The delivery date for PO-4436 has changed to 02/03/2027.", "2027-02-03")],
    27: [claim("PO-4409", "the switches on PO-4409 will leave our warehouse on January 20, 2027.", "2027-01-20", timing="shipping")],
    28: [claim(None, "your 800G optics will now arrive on February 2, 2027.", "2027-02-02")],
    29: [claim("PO-4471", "PO-4471 will be delivered on February 12, 2027.", "2027-02-12")],
    30: [claim("PO-4427", "PO-4427 is delayed because of a strike at the port.", timing="not_given")],
    31: [claim("PO-4433", "24 switches on PO-4433 will arrive late, on January 29, 2027.", "2027-01-29", qty=24)],
    32: [claim("PO-4436", "PO-4436 will be delivered to Columbus on February 15, 2027.", "2027-02-15")],
    33: [claim("PO-4427", "we expect to deliver PO-4427 in the week of March 8, 2027.", timing="approximate")],
    34: [claim("PO-4438", "They will arrive on February 12, 2027.", "2027-02-12", part_of_order=True)],
    35: [claim("PO-4421", "PO-4421 will arrive on January 25, 2026.", "2026-01-25")],
    36: [claim("PO-4417", "PO-4417 will be delivered on March 30, 2027.", "2027-03-30")],
    37: [claim("PO-4417", "PO-4417 will be delivered on February 10, 2027.", "2027-02-10")],
    38: [], 39: [], 40: [],
}


@pytest.fixture
def con():
    c = db.create(":memory:")
    yield c
    c.close()


@pytest.fixture
def state(con):
    return db.load_state(con)


def run(state, number, *claims):
    return check(state, CASES[number].email, Reading(changes=list(claims) or IDEAL[number]))


def test_there_are_40_emails_of_every_kind():
    assert sorted(CASES) == list(range(1, 41))
    assert [sum(c.kind == k for c in CASES.values()) for k in ("clear", "review", "blocked", "nothing")] == [23, 12, 2, 3]


@pytest.mark.parametrize("number", range(1, 41))
def test_a_perfect_reader_gets_every_email_right(state, number):
    changes = run(state, number) if IDEAL[number] else []
    assert passed(CASES[number], changes, state), changes


# ---------------------------------------------------------------- dates

@pytest.mark.parametrize("start, amount, unit, end", [
    ("2027-01-08", 3, "weeks", "2027-01-29"),
    ("2027-01-31", 1, "months", "2027-02-28"),       # no 31 February
    ("2026-12-15", 2, "months", "2027-02-15"),
    ("2027-01-15", -1, "months", "2026-12-15"),
    ("2027-01-15", 1, "business_days", "2027-01-18"),  # Friday to Monday
    ("2027-01-18", -1, "business_days", "2027-01-15"),
])
def test_shift(start, amount, unit, end):
    assert shift(date.fromisoformat(start), amount, unit) == date.fromisoformat(end)


def test_reading_dates():
    assert dates_in("from 3 Feb 2027, March 5th, 2027 to 2027-04-01 or 30 February 2027") == [date(2027, 3, 5), date(2027, 4, 1)]
    assert two_way_dates("02/03/2027") == [date(2027, 2, 3), date(2027, 3, 2)]
    assert two_way_dates("02/13/2027") == two_way_dates("03/03/2027") == []


# ---------------------------------------------------------------- a reader that makes mistakes

GOOD = "PO-4402 is February 3, 2027"


@pytest.mark.parametrize("bad, problem", [
    (claim("PO-4402", "PO-4402 will arrive on February 3, 2027.", "2027-02-03"), "isn't in the email"),
    (claim("PO-4402", "", "2027-02-03"), "isn't in the email"),
    (claim("PO-4402", GOOD, "2027-02-10"), "date isn't in the quoted sentence"),
    (claim("PO-4402", GOOD, shift=(5, "weeks", "promised_date")), "length of the delay isn't in the quoted"),
    (claim("PO-4402", GOOD, "2027-02-03", shift=(3, "weeks", "promised_date")), "don't match"),
    (claim("PO-4402", GOOD, "2027-02-03", qty=-2), "isn't a positive number"),
    (claim("PO-4402", GOOD, "2027-02-03", timing="not_given"), "doesn't give a new date"),
    (claim("PO-4402", GOOD, "2027-02-03", doubt="Two dates are given."), "Two dates are given"),
])
def test_a_reader_mistake_goes_to_a_person(state, bad, problem):
    [c] = run(state, 2, bad)
    assert c.status == REVIEW and any(problem in p for p in c.problems), c.problems


def test_two_dates_for_one_order_go_to_a_person(state):
    both = run(state, 16, IDEAL[16][0], claim("PO-4402", "yesterday's message, which gave February 10 for PO-4402", "2027-02-10"))
    assert [c.status for c in both] == [REVIEW, REVIEW]


def test_old_messages_under_the_email_cannot_be_quoted(state):
    [c] = run(state, 9, claim("PO-4427", "It might be February 26 but please do not plan on that yet.", "2027-02-26"))
    assert c.status == REVIEW


@pytest.mark.parametrize("day, timing", [("2027-02-03", "arrival"), (None, "arrival"), (None, "not_given")])
def test_a_two_way_date_offers_both_dates(state, day, timing):
    [c] = run(state, 26, claim("PO-4436", "The delivery date for PO-4436 has changed to 02/03/2027.", day, timing=timing))
    assert c.status == REVIEW and c.proposed is None and c.options == [date(2027, 2, 3), date(2027, 3, 2)]


def test_an_unclear_start_offers_both_dates(state):
    [c] = run(state, 25)
    assert c.proposed is None and c.options == [date(2026, 12, 30), date(2027, 1, 29)]


@pytest.mark.parametrize("sender, status", [
    ("Ana <ANA@LUMENAR.EXAMPLE>", READY),
    ('"ana@lumenar.example" <x@evil.example>', BLOCKED),
    ("ana@lumenar.example.evil.example", BLOCKED),
    ("ana@notlumenar.example", BLOCKED),
    ("", BLOCKED),
])
def test_only_the_real_address_counts(state, sender, status):
    [c] = check(state, CASES[1].email.model_copy(update={"sender": sender}), Reading(changes=IDEAL[1]))
    assert c.status == status


# ---------------------------------------------------------------- saving

def test_an_approved_email_would_move_the_right_units(state):
    after = with_change(state, "PO-4417", date(2027, 1, 29))
    assert [p.days_late for p in schedule(after)["DAL-1"]] == [0, 17, 3, 3]
    split = state
    for c in run(state, 19):
        split = with_change(split, c.po, c.proposed, c.claim.qty)
    assert sorted((l.qty, l.due) for l in split.lines if l.po == "PO-4425") == [(4, date(2027, 3, 12)), (4, date(2027, 3, 26))]
    assert [l.due for l in state.lines if l.po == "PO-4425"] == [date(2027, 3, 5)]


def test_a_repeated_email_is_not_read_again(con):
    calls = []

    def reader(email):
        calls.append(email)
        return Reading(changes=IDEAL[19])

    first, second = (receive(con, CASES[19].email, reader, "test") for _ in range(2))
    assert first == (1, True) and second == (1, False) and len(calls) == 1
    rows = con.execute("SELECT po_number, qty, proposed_date, status FROM changes").fetchall()
    assert [tuple(r) for r in rows] == [("PO-4425", 4, "2027-03-12", "ready"), ("PO-4425", 4, "2027-03-26", "ready")]


@pytest.mark.parametrize("number", range(1, 41))
def test_every_result_can_be_saved(con, number):
    receive(con, CASES[number].email, lambda e: Reading(changes=IDEAL[number]), "test")
    assert con.execute("SELECT count(*) FROM changes").fetchone()[0] == len(IDEAL[number])


def test_a_failed_read_can_be_tried_again(con):
    def broken(email):
        raise readers.ReadFailed("no connection")
    with pytest.raises(readers.ReadFailed):
        receive(con, CASES[1].email, broken, "test")
    assert receive(con, CASES[1].email, lambda e: Reading(changes=IDEAL[1]), "test") == (1, True)


def test_a_blocked_change_can_never_be_approved(con):
    receive(con, CASES[36].email, lambda e: Reading(changes=IDEAL[36]), "test")
    for status in ("ready", "approved"):
        with pytest.raises(db.sqlite3.IntegrityError):
            con.execute("UPDATE changes SET status = ?, decided_by = 'abu'", (status,))


# ---------------------------------------------------------------- Claude, with a stand-in for the API

def fake_claude(handler):
    return anthropic.Anthropic(api_key="test", base_url="https://api.test", max_retries=0,
                               http_client=httpx.Client(transport=httpx.MockTransport(handler)))


def answer(text, stop="end_turn"):
    return httpx.Response(200, json={
        "id": "m", "type": "message", "role": "assistant", "model": readers.MODEL, "stop_reason": stop,
        "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 5},
        "content": [{"type": "text", "text": text}] if text else []})


def test_the_request_to_claude():
    sent = []

    def handler(request):
        sent.append((request.headers, json.loads(request.content)))
        return answer(Reading(changes=IDEAL[1]).model_dump_json())

    reading, usage = readers.ask_claude(CASES[1].email, fake_claude(handler))
    assert reading.changes == IDEAL[1] and usage.output_tokens == 5
    headers, body = sent[0]
    assert body["model"] == "claude-opus-5-5" and body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in headers["anthropic-beta"]
    assert body["output_config"]["effort"] == "medium" and body["output_config"]["format"]["type"] == "json_schema"
    assert "tool_choice" not in body and "thinking" not in body and "temperature" not in body
    assert "Sent: Monday 2026-12-14" in body["messages"][0]["content"]


@pytest.mark.parametrize("response, message", [
    (answer("", "refusal"), "declined"),
    (answer('{"changes": [', "max_tokens"), "expected form|cut short"),
    (httpx.Response(401, json={"error": {"type": "authentication_error", "message": "bad key"}}), "sign-in"),
    (httpx.Response(529, json={"error": {"type": "overloaded_error", "message": "busy"}}), "529"),
])
def test_a_bad_answer_is_explained(response, message):
    with pytest.raises(readers.ReadFailed, match=message):
        readers.ask_claude(CASES[1].email, fake_claude(lambda r: response))


def test_the_saved_rules_score_is_current(state):
    saved = json.loads((readers.ROOT / "evals" / "results" / "rules.json").read_text(encoding="utf-8"))
    now = {n: passed(c, check(state, c.email, readers.read_with_rules(c.email)), state) for n, c in CASES.items()}
    assert {r["email"]: r["passed"] for r in saved["emails"]} == now
