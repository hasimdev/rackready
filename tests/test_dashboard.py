from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from app import db, decisions

ROOT = Path(__file__).resolve().parent.parent
APP = str(ROOT / "streamlit_app.py")


@pytest.fixture(autouse=True)
def own_database(tmp_path, monkeypatch):
    """Tests never touch the database you use yourself."""
    monkeypatch.setattr(db, "DEFAULT_DB", tmp_path / "test.db")
    st.cache_resource.clear()
    st.cache_data.clear()


def metrics(at):
    return {m.label: m.value for m in at.metric}


def press(at, label):
    next(b for b in at.button if b.label == label).click().run()
    assert not at.exception


def test_demo_from_delay_to_fixed():
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception and metrics(at)["Delay cost"] == "$293,760"
    press(at, "Try the demo delay")
    assert metrics(at)["Delay cost"] == "$691,200" and metrics(at)["Pods late"] == "4 of 9"
    text = " ".join(m.value for m in at.markdown)
    assert "$" not in text.replace(r"\$", "")  # a bare $ would show up as garbled math
    press(at, "Add to plan")
    press(at, "Add to plan")
    assert metrics(at) == {"Delay cost": "$0", "Pods late": "0 of 9", "Late days, all pods": "0",
                           "Cost of chosen fixes": "$20,000"}
    assert next(m.delta for m in at.metric if m.label == "Delay cost") == "-$691,200"
    press(at, "Remove")
    assert metrics(at)["Cost of chosen fixes"] == "$14,000"
    press(at, "Clear the delay")
    assert metrics(at)["Delay cost"] == "$293,760"


def read_email(at, number):
    at.selectbox(key="sample").select_index(number - 1).run()
    press(at, "Read email")
    return " ".join(x.value for x in [*at.markdown, *at.text, *at.code]).replace("\\", "")


def test_reading_supplier_emails():
    at = AppTest.from_file(str(ROOT / "views" / "emails.py"), default_timeout=60).run()
    assert not at.exception
    at.button_group[0].set_value("Simple rules").run()
    text = read_email(at, 1)
    assert "From 8 Jan 2027 to **29 Jan 2027**, 21 days later" in text and "up by **$397,440**" in text
    assert "Ready to approve" in text and "Dallas 2" in list(at.dataframe[0].value["Pod"])
    press(at, "Read email")
    assert "read before" in at.info[0].value
    con = db.connect(db.DEFAULT_DB)
    decisions.approve(con, 1, "abu (U1)")     # as if it was approved in Slack
    con.close()
    at.run()
    text = " ".join(x.value for x in [*at.markdown, *at.text])
    assert "Approved by abu (U1)" in text and "Jira ticket waiting" in text and "Moved to **29 Jan 2027**" in text
    assert "What approving PO-4417 did" in [s.value for s in at.subheader]
    text = read_email(at, 36)
    assert "Blocked" in text and "lumenar-orders.example isn't a supplier's email domain" in text
    assert "If you approve" not in " ".join(s.value for s in at.subheader)
    assert not any("lumenar-orders" in m.value for m in at.markdown)  # markdown would turn it into a link
    assert "No date change found" in read_email(at, 38)
    assert len(at.dataframe[-1].value) == 3  # the repeated email is listed once


def test_claude_without_a_sign_in_explains_itself(monkeypatch):
    from app import readers

    def refuse(email):
        raise readers.ReadFailed("Claude isn't signed in.")

    monkeypatch.setitem(readers.READERS, "Claude", refuse)
    at = AppTest.from_file(str(ROOT / "views" / "emails.py"), default_timeout=60).run()
    at.button_group[0].set_value("Claude").run()
    read_email(at, 1)
    assert at.error[0].value == "Claude isn't signed in. Nothing was saved."
