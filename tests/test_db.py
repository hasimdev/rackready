import shutil
import sqlite3
from datetime import date

import pytest

from app import db
from app.engine import delay_cost, schedule
from app.options import apply_fix, find_fixes


@pytest.fixture
def con():
    c = db.create(":memory:")
    yield c
    c.close()


def add_change(con, status="ready", message_id="m1"):
    cur = con.execute("INSERT INTO emails (message_id, sender, sent_date, subject, body) "
                      "VALUES (?, 'ana@lumenar.example', '2026-12-14', 's', 'b')", (message_id,))
    return con.execute("INSERT INTO changes (email_id, po_number, quote, proposed_date, status) "
                       "VALUES (?, 'PO-4417', 'q', '2027-01-29', ?)", (cur.lastrowid, status)).lastrowid


def test_sample_data_loads_completely(con):
    count = lambda t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
    assert (count("clusters"), count("pods"), count("order_lines"), count("milestones")) == (3, 9, 11, 10)
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []


def test_state_matches_the_tables(con):
    s = db.load_state(con)
    assert s.as_of == date(2026, 12, 14) and s.install_days == 17
    dallas = s.clusters["DAL-1"]
    assert dallas.per_pod["optic"] == 512 and dallas.shared == {"spine": 4}
    assert [g.pods for g in dallas.gates if "Power" in g.name] == [[1, 2], [3, 4]]


def test_every_cluster_has_enough_on_order(con):
    assert all(p.live for pods in schedule(db.load_state(con)).values() for p in pods)


def test_the_demo_story(con):
    """Worked out by hand. Dallas is on plan until the optics slip three weeks."""
    s = db.load_state(con)
    late = lambda c: [p.days_late for p in schedule(s)[c]]
    assert late("DAL-1") == [0, 0, 0, 0] and late("PHX-1") == [0, 0, 0] and late("CMH-1") == [17, 0]
    con.execute("UPDATE order_lines SET promised_date = '2027-01-29' WHERE po_number = 'PO-4417'")
    s = db.load_state(con)
    # optics 29 Jan + 17 days = 15 Feb; targets are 29 Jan and 12 Feb
    assert late("DAL-1") == [0, 17, 3, 3]
    # 17+3+3 Dallas days + 17 Columbus days, 288 GPUs, 24 hours, $2.50
    assert delay_cost(s, schedule(s)) == 40 * 288 * 24 * 2.5 == 691_200


def test_reserved_stock_is_never_offered(con):
    con.execute("UPDATE order_lines SET promised_date = '2027-01-29' WHERE po_number = 'PO-4417'")
    donors = {f.donor for f in find_fixes(db.load_state(con)) if f.kind == "swap" and f.part == "optic"}
    assert donors == {"PHX-1"}


@pytest.mark.parametrize("sql", [
    "UPDATE order_lines SET promised_date = '29/01/2027' WHERE po_number = 'PO-4417'",
    "UPDATE order_lines SET promised_date = '2027-02-30' WHERE po_number = 'PO-4417'",
    "UPDATE order_lines SET original_date = '2027-01-01'",
    "UPDATE stock SET reserved_qty = qty + 1, reserved_reason = 'x'",
    "UPDATE stock SET reserved_qty = 1 WHERE qty > 0 AND reserved_qty = 0",
    "UPDATE order_lines SET part_id = 'nope'",
    "INSERT INTO milestone_pods VALUES ('DAL-1-power-a', 'DAL-1', 9)",
    "INSERT INTO milestone_pods VALUES ('DAL-1-power-a', 'PHX-1', 3)",
    "UPDATE history SET actor = 'someone else'",
    "DELETE FROM history",
])
def test_bad_data_is_refused(con, sql):
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(sql)


def test_a_change_is_decided_once(con):
    cid = add_change(con)
    approve = "UPDATE changes SET status = 'approved', decided_by = 'abu' WHERE id = ?"
    con.execute(approve, (cid,))
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(approve, (cid,))


def test_a_change_needing_review_cannot_be_approved(con):
    cid = add_change(con, "needs_review")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("UPDATE changes SET status = 'approved', decided_by = 'abu' WHERE id = ?", (cid,))


def test_same_email_and_second_ticket_are_refused(con):
    cid = add_change(con)
    with pytest.raises(sqlite3.IntegrityError):
        add_change(con)
    con.execute("INSERT INTO tickets (change_id) VALUES (?)", (cid,))
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO tickets (change_id) VALUES (?)", (cid,))


def test_bad_file_names_the_line_and_leaves_no_database(tmp_path):
    folder = tmp_path / "data"
    shutil.copytree(db.SAMPLE, folder)
    f = folder / "order_lines.csv"
    f.write_text(f.read_text(encoding="utf-8").replace("lumenar", "unknown", 1), encoding="utf-8")
    target = tmp_path / "x.db"
    with pytest.raises(db.BadData, match=r"order_lines.csv, line 4"):
        db.create(target, folder)
    assert not target.exists()


def test_swapped_parts_take_time_to_arrive(con):
    """Optics take 4 days from Phoenix and the cooling unit takes 5. Both still arrive in time."""
    con.execute("UPDATE order_lines SET promised_date = '2027-01-29' WHERE po_number = 'PO-4417'")
    s = db.load_state(con)
    swaps = [f for f in find_fixes(s) if f.donor == "PHX-1"]
    assert sorted((f.part, f.cost) for f in swaps) == [("cdu", 14000), ("optic", 6000)]
    for f in swaps:
        s = apply_fix(s, f)
    assert {l.part: l.due for l in s.lines if l.moved_by_us} == {
        "optic": date(2026, 12, 18), "cdu": date(2026, 12, 19)}
    assert delay_cost(s, schedule(s)) == 0
