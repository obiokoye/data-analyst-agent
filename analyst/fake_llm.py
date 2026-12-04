"""Fake LLM clients: used by the tests and by demo mode (no API key needed).

Both mimic the tiny part of the OpenAI SDK the agent uses:
`client.chat.completions.create(...)` returning `.choices[0].message`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from types import SimpleNamespace as NS
from typing import Any, Callable, Iterable

# --- helpers to build OpenAI-shaped replies ---------------------------------


def tool_call(call_id: str, name: str, args: dict[str, Any]) -> NS:
    return NS(id=call_id, type="function", function=NS(name=name, arguments=json.dumps(args)))


def reply(content: str | None = None, tool_calls: list[NS] | None = None) -> NS:
    return NS(choices=[NS(message=NS(content=content, tool_calls=tool_calls))])


class FakeClient:
    """Replays scripted replies in order. A reply may be a callable(messages) -> reply."""

    def __init__(self, replies: Iterable[NS | Callable[[list[dict[str, Any]]], NS]]):
        self._replies = iter(replies)
        self.calls: list[dict[str, Any]] = []
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kwargs: Any) -> NS:
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        nxt = next(self._replies)
        return nxt(kwargs["messages"]) if callable(nxt) else nxt


# --- demo mode -----------------------------------------------------------------


@dataclass(frozen=True)
class Code:
    code: str
    purpose: str


Final = Callable[[str], str]  # receives the last tool output, returns the answer text
Script = list[Code | Final]


def _series(output: str) -> list[tuple[str, float]]:
    """Parse the text of a pandas Series ("Lagos   40163000") into (label, value) pairs."""
    pairs = []
    for line in output.splitlines():
        parts = line.strip().rsplit(None, 1)
        if len(parts) == 2 and not line.startswith(("Name:", "Freq:", "[")):
            try:
                pairs.append((parts[0].strip(), float(parts[1])))
            except ValueError:
                continue
    return pairs


def _month(label: str) -> str:
    """'2026-01' -> 'Jan 2026' (falls back to the label unchanged)."""
    from datetime import datetime

    try:
        return datetime.strptime(label, "%Y-%m").strftime("%b %Y")
    except ValueError:
        return label


def _naira(value: float) -> str:
    return f"₦{value / 1e6:,.1f}M" if value >= 1e6 else f"₦{value:,.0f}"


def _safe(fn: Final) -> Final:
    def wrapped(output: str) -> str:
        try:
            return fn(output)
        except (IndexError, ValueError, ZeroDivisionError):
            return "Done. The result is in the table above."
    return wrapped


@_safe
def _region_answer(out: str) -> str:
    rows = _series(out)
    total = sum(v for _, v in rows)
    (top, top_v), (second, second_v) = rows[0], rows[1]
    return (f"**{top}** had the highest revenue at {_naira(top_v)}, {top_v / total:.0%} of the total. "
            f"{second} came second with {_naira(second_v)}.")


@_safe
def _trend_answer(out: str) -> str:
    rows = _series(out)
    peak = max(rows, key=lambda r: r[1])
    low = min(rows, key=lambda r: r[1])
    return (f"Revenue peaked in **{_month(peak[0])}** at {_naira(peak[1])} and was lowest in {_month(low[0])} "
            f"({_naira(low[1])}). The line chart shows the month-by-month trend.")


@_safe
def _product_answer(out: str) -> str:
    rows = _series(out)
    (top, top_v), (second, second_v) = rows[0], rows[1]
    return (f"**{top}** is the best seller with {top_v:,.0f} units, "
            f"{top_v / second_v:.1f}x more than {second} ({second_v:,.0f} units).")


@_safe
def _channel_answer(out: str) -> str:
    rows = _series(out.split("--- by channel ---")[-1])
    top, top_v = rows[0]
    return (f"**{top}** is the biggest channel overall ({_naira(top_v)}). "
            f"The table breaks revenue down by region and channel.")


def _overview_answer(out: str) -> str:
    return ("Demo mode: scripted AI replies only cover the suggested questions about the sample sales data, "
            "so here is a summary of every column instead. Add a GEMINI_API_KEY to .env to ask anything.")


SAMPLE_SCRIPTS: list[tuple[tuple[str, ...], Script]] = [
    (("channel",), [
        Code(
            'result = df.pivot_table(index="region", columns="channel", values="revenue", aggfunc="sum")\n'
            'print("--- by channel ---")\n'
            'print(df.groupby("channel")["revenue"].sum().sort_values(ascending=False).to_string())',
            "revenue by region and channel",
        ),
        _channel_answer,
    ]),
    (("month", "trend", "over time"), [
        Code(
            'monthly = df.groupby(df["Date"].dt.to_period("M"))["revenue"].sum()\nresult = monthly',
            "monthly revenue",
        ),
        Code(
            'monthly = df.groupby(df["date"].dt.to_period("M"))["revenue"].sum()\n'
            "result = monthly\n"
            'ax = monthly.div(1e6).plot(marker="o", color="#C9A54A")\n'
            'ax.set_title("Monthly revenue")\nax.set_xlabel("")\nax.set_ylabel("NGN millions")',
            "monthly revenue (fixed column name)",
        ),
        _trend_answer,
    ]),
    (("product", "best-selling", "best selling", "units"), [
        Code(
            'result = df.groupby("product")["units"].sum().sort_values(ascending=False)\n'
            'ax = result.sort_values().plot(kind="barh", color="#C23B4E")\n'
            'ax.set_title("Units sold by product")\nax.set_xlabel("Units")\nax.set_ylabel("")',
            "units sold per product",
        ),
        _product_answer,
    ]),
    (("region",), [
        Code(
            'result = df.groupby("region")["revenue"].sum().sort_values(ascending=False)\n'
            'ax = result.div(1e6).plot(kind="bar", color="#2F8F75")\n'
            'ax.set_title("Revenue by region")\n'
            'ax.set_xlabel("")\nax.set_ylabel("NGN millions")\nplt.xticks(rotation=0)',
            "total revenue per region",
        ),
        _region_answer,
    ]),
]

OVERVIEW_SCRIPT: Script = [
    Code('result = df.describe(include="all").T', "summary of every column"),
    _overview_answer,
]

SAMPLE_QUESTIONS = [
    "Which region had the highest revenue?",
    "Show the monthly revenue trend",
    "What's our best-selling product by units?",
    "Break down revenue by region and channel",
]


class DemoClient:
    """Picks a scripted conversation from the question's keywords and plays it step by step."""

    def __init__(self) -> None:
        self.chat = NS(completions=NS(create=self._create))
        self._counter = 0

    def _create(self, **kwargs: Any) -> NS:
        messages: list[dict[str, Any]] = kwargs["messages"]
        last_user = max(i for i, m in enumerate(messages) if m["role"] == "user")
        question = str(messages[last_user]["content"]).lower()
        turns_so_far = sum(1 for m in messages[last_user + 1:] if m["role"] == "assistant")
        is_sample = "Dataset 'sample_sales.csv'" in str(messages[0]["content"])

        script = OVERVIEW_SCRIPT
        if is_sample:
            for keywords, candidate in SAMPLE_SCRIPTS:
                if any(re.search(rf"\b{re.escape(k)}", question) for k in keywords):
                    script = candidate
                    break

        turn = script[min(turns_so_far, len(script) - 1)]
        if isinstance(turn, Code):
            self._counter += 1
            return reply(tool_calls=[tool_call(f"demo_{self._counter}", "run_pandas",
                                               {"code": turn.code, "purpose": turn.purpose})])
        last_tool = next((m["content"] for m in reversed(messages) if m["role"] == "tool"), "")
        return reply(content=turn(str(last_tool)))
