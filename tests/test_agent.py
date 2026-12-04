"""Agent loop tests: a FakeClient replays scripted model replies, so no API key is needed."""

from __future__ import annotations

import pandas as pd

from analyst import AnalystAgent
from analyst.dataset import load_sample
from analyst.fake_llm import SAMPLE_QUESTIONS, DemoClient, FakeClient, reply, tool_call

DF = pd.DataFrame({"product": ["Lamp", "Bulb", "Bulb"], "units": [3, 10, 5]})


def test_agent_runs_code_then_answers():
    client = FakeClient([
        reply(tool_calls=[tool_call("c1", "run_pandas", {
            "code": 'result = df.groupby("product")["units"].sum()', "purpose": "units per product"})]),
        reply(content="Bulb sold 15 units."),
    ])
    agent = AnalystAgent(client=client, model="fake", df=DF)

    answer, steps = agent.ask("Which product sold most?")

    assert answer == "Bulb sold 15 units."
    assert len(steps) == 1 and steps[0].ok and steps[0].purpose == "units per product"
    # The tool output goes back to the model on the second call.
    tool_msg = client.calls[1]["messages"][-1]
    assert tool_msg["role"] == "tool" and tool_msg["tool_call_id"] == "c1"
    assert "Bulb" in tool_msg["content"] and "15" in tool_msg["content"]


def test_system_prompt_describes_dataset():
    client = FakeClient([reply(content="ok")])
    AnalystAgent(client=client, model="fake", df=DF, dataset_name="shop.csv").ask("hi")
    system = client.calls[0]["messages"][0]["content"]
    assert "Dataset 'shop.csv': 3 rows, 2 columns" in system
    assert "- units (int64)" in system


def test_agent_feeds_errors_back_so_model_can_fix_code():
    client = FakeClient([
        reply(tool_calls=[tool_call("c1", "run_pandas", {"code": "result = df['Units'].sum()"})]),
        reply(tool_calls=[tool_call("c2", "run_pandas", {"code": "result = df['units'].sum()"})]),
        reply(content="18 units in total."),
    ])
    answer, steps = AnalystAgent(client=client, model="fake", df=DF).ask("Total units?")

    assert [s.ok for s in steps] == [False, True]
    error_msg = client.calls[1]["messages"][-1]["content"]
    assert error_msg.startswith("ERROR: KeyError") and "Fix the code" in error_msg
    assert steps[1].output == "18"
    assert answer == "18 units in total."


def test_unsafe_code_is_blocked_and_reported():
    client = FakeClient([
        reply(tool_calls=[tool_call("c1", "run_pandas", {"code": "import os\nresult = os.listdir('/')"})]),
        reply(content="I can't do that."),
    ])
    _, steps = AnalystAgent(client=client, model="fake", df=DF).ask("list files")
    assert not steps[0].ok and "Blocked by safety check" in (steps[0].error or "")


def test_bad_tool_arguments_do_not_crash():
    bad = reply(tool_calls=[tool_call("c1", "run_pandas", {"purpose": "no code"})])
    client = FakeClient([bad, reply(content="sorry")])
    _, steps = AnalystAgent(client=client, model="fake", df=DF).ask("x")
    assert "code" in (steps[0].error or "")


def test_agent_stops_after_max_steps():
    looping = [reply(tool_calls=[tool_call(f"c{i}", "run_pandas", {"code": "result = 1"})]) for i in range(10)]
    answer, steps = AnalystAgent(client=FakeClient(looping), model="fake", df=DF, max_steps=3).ask("loop")
    assert "too many analysis steps" in answer and len(steps) == 3


def test_history_is_kept_between_questions():
    client = FakeClient([reply(content="first"), reply(content="second")])
    agent = AnalystAgent(client=client, model="fake", df=DF)
    agent.ask("one")
    agent.ask("two")
    roles = [m["role"] for m in client.calls[1]["messages"]]
    assert roles == ["system", "user", "assistant", "user"]


# --- demo mode: the scripted conversations must run for real against the sample data ---

def test_demo_scripts_answer_every_suggested_question():
    agent = AnalystAgent(client=DemoClient(), model="demo", df=load_sample(), dataset_name="sample_sales.csv")
    for question in SAMPLE_QUESTIONS:
        answer, steps = agent.ask(question)
        assert steps and steps[-1].ok, question
        assert "**" in answer, f"expected a data-backed answer for: {question}"


def test_demo_region_answer_matches_the_data():
    df = load_sample()
    top = df.groupby("region")["revenue"].sum().idxmax()
    agent = AnalystAgent(client=DemoClient(), model="demo", df=df, dataset_name="sample_sales.csv")
    answer, steps = agent.ask("Which region had the highest revenue?")
    assert answer.startswith(f"**{top}**")
    assert steps[0].chart_png


def test_demo_trend_shows_self_correction():
    agent = AnalystAgent(client=DemoClient(), model="demo", df=load_sample(), dataset_name="sample_sales.csv")
    _, steps = agent.ask("Show the monthly revenue trend")
    assert [s.ok for s in steps] == [False, True]
    assert "KeyError" in (steps[0].error or "")


def test_demo_on_other_csv_falls_back_to_overview():
    agent = AnalystAgent(client=DemoClient(), model="demo", df=DF, dataset_name="mine.csv")
    answer, steps = agent.ask("Which region had the highest revenue?")
    assert answer.startswith("Demo mode") and steps[0].ok and steps[0].table
