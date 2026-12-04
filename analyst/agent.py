"""The data-analyst agent loop.

1. The system prompt describes the dataset (columns, types, first rows).
2. The model answers by calling `run_pandas` with code it writes.
3. We run the code in the sandbox and send back the result or the error.
4. If the code failed, the model reads the error and tries again (self-correction).
5. When it has what it needs, it replies in plain text.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

import pandas as pd

from .dataset import describe_for_model
from .sandbox import run_code

SYSTEM_PROMPT = """You are a careful data analyst. The user has loaded a CSV into a pandas DataFrame named `df`.
To answer, call the `run_pandas` tool with Python code. Rules for the code:
- `df`, `pd`, `np` and `plt` (matplotlib.pyplot) are ready. No imports, no file access.
- Assign the final answer (a DataFrame, Series or number) to a variable named `result`.
- If a chart helps, draw ONE matplotlib chart with plt and give it a title and axis labels.
- If the tool returns an error, read it, fix the code and call the tool again.
Never invent numbers: only report what the tool returned. Reply in 1-3 short sentences.

{dataset}"""

RUN_PANDAS_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "run_pandas",
        "description": "Run Python/pandas code against the DataFrame `df`. Set `result`; optionally draw a chart with plt.",
        "parameters": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "Python code using df, pd, np, plt. Must set `result`."},
                "purpose": {"type": "string", "description": "One short phrase: what this step computes."},
            },
            "required": ["code"],
        },
    },
}


@dataclass
class Step:
    """One tool call, kept for the UI."""

    code: str
    purpose: str
    ok: bool
    output: str
    error: str | None = None
    table: dict[str, Any] | None = None
    chart_png: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class AnalystAgent:
    client: Any  # an openai.OpenAI-compatible client
    model: str
    df: pd.DataFrame
    dataset_name: str = "data.csv"
    max_steps: int = 5
    timeout: float = 15.0
    on_step: Callable[[Step], None] | None = None
    messages: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        dataset = describe_for_model(self.df, self.dataset_name)
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT.format(dataset=dataset)}]

    def ask(self, question: str) -> tuple[str, list[Step]]:
        self.messages.append({"role": "user", "content": question})
        steps: list[Step] = []

        for _ in range(self.max_steps):
            response = self.client.chat.completions.create(
                model=self.model, messages=self.messages, tools=[RUN_PANDAS_SCHEMA]
            )
            msg = response.choices[0].message
            tool_calls = msg.tool_calls or []

            entry: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
            if tool_calls:
                entry["tool_calls"] = [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in tool_calls
                ]
            self.messages.append(entry)

            if not tool_calls:
                return (msg.content or "").strip(), steps

            for tc in tool_calls:
                step = self._run_tool(tc.function.name, tc.function.arguments)
                steps.append(step)
                if self.on_step:
                    self.on_step(step)
                feedback = step.output if step.ok else f"ERROR: {step.error}\nFix the code and try again."
                self.messages.append({"role": "tool", "tool_call_id": tc.id, "content": feedback})

        return "I stopped after too many analysis steps. Try a narrower question.", steps

    def _run_tool(self, name: str, raw_args: str) -> Step:
        if name != "run_pandas":
            return Step(code="", purpose=name, ok=False, output="", error=f"unknown tool '{name}'")
        try:
            args = json.loads(raw_args or "{}")
            code = str(args["code"])
        except (json.JSONDecodeError, KeyError, TypeError):
            return Step(code=raw_args, purpose="", ok=False, output="", error="arguments must be JSON with a 'code' field")

        result = run_code(code, self.df, timeout=self.timeout)
        return Step(
            code=code,
            purpose=str(args.get("purpose", "")),
            ok=result.ok,
            output=result.text,
            error=result.error,
            table=result.table,
            chart_png=result.chart_png,
        )
