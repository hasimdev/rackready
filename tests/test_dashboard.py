from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "streamlit_app.py")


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
