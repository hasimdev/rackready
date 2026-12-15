"""How dates and amounts are written on screen."""
from __future__ import annotations


def day(d) -> str:
    return f"{d.day} {d:%b}"


def days(n: int) -> str:
    return f"{n} day" if n == 1 else f"{n} days"


def money(x: float) -> str:
    return f"{'-' if x < 0 else ''}${abs(x):,.0f}"


def text_money(x: float) -> str:
    """For sentences. Streamlit reads a bare $ as the start of a formula."""
    return money(x).replace("$", r"\$")
