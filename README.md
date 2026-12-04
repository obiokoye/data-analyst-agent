# 📊 Data Analyst Agent

> **Day 25 of [30 Days of AI Agents](https://github.com/obiokoye)**: upload a CSV, ask a question in plain English, and the agent writes pandas code, runs it in a sandbox, fixes its own errors and answers with a table and a chart.

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![Tests](https://github.com/obiokoye/data-analyst-agent/actions/workflows/tests.yml/badge.svg)
![License](https://img.shields.io/badge/license-MIT-green)

![Data Analyst Agent in demo mode: the first attempt fails with KeyError 'Date', the agent fixes the column name and draws the monthly revenue chart](docs/screenshot.png)

## What it shows

- **Code-writing agent (code as a tool)**: instead of fixed tools like "sum column", the model gets one tool, `run_pandas`, and writes the analysis code itself. This is how ChatGPT's data analysis and similar products work.
- **Self-correction loop**: when the code fails (`KeyError: 'Date'`), the error goes back to the model as the tool result, and it fixes the code and tries again. A `max_steps` limit stops runaway loops.
- **Guardrails for model-written code**: an AST check blocks imports, dunder tricks (`__class__`), `eval`/`exec`/`open`, and pandas methods that read or write files (`read_*`, `to_csv`, ...). Code then runs in a separate process with limited built-ins and a timeout.
- **Grounded answers**: the system prompt contains the real schema and first rows, and the model is told to report only numbers the tool returned.
- **Swappable providers**: Gemini, Groq, OpenAI or Anthropic through one OpenAI-compatible client. Switch with a single `.env` value.
- **Tests without API keys**: a fake client replays scripted model replies, so CI runs for free. The same fake powers demo mode.

## Quick start

```bash
git clone https://github.com/obiokoye/data-analyst-agent.git
cd data-analyst-agent
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # add a free Gemini key from https://aistudio.google.com/apikey
uvicorn app:app --reload
```

Open http://localhost:8000, click **Use sample sales data** (or drop in your own CSV) and ask a question.

### Windows (PowerShell or Command Prompt)

```bat
git clone https://github.com/obiokoye/data-analyst-agent.git
cd data-analyst-agent
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
uvicorn app:app --reload
```

On Windows each code run starts a fresh Python process (`spawn`), so the first answer takes a second or two longer than on Linux or macOS.

## Demo mode

No key? Leave `GEMINI_API_KEY` empty or set `DEMO_MODE=true`. The header shows **Demo mode: scripted AI replies** and a scripted model answers the four suggested questions about `data/sample_sales.csv`. The code still runs for real in the sandbox, so the tables, charts and numbers are real. One script deliberately uses the wrong column name first, so you can watch the self-correction loop. Questions outside the scripts (or about your own CSV) get a summary of every column.

## Providers

| `LLM_PROVIDER` | Key variable        | Default model             | Free tier |
|----------------|---------------------|---------------------------|-----------|
| `gemini`       | `GEMINI_API_KEY`    | `gemini-2.5-flash`        | ✅ |
| `groq`         | `GROQ_API_KEY`      | `llama-3.3-70b-versatile` | ✅ |
| `openai`       | `OPENAI_API_KEY`    | `gpt-4o-mini`             | ❌ |
| `anthropic`    | `ANTHROPIC_API_KEY` | `claude-haiku-4-5`        | ❌ |

Override the model with `LLM_MODEL=...` and the code time limit with `CODE_TIMEOUT=15` (seconds).

## Project structure

```text
analyst/
  agent.py       # the agent loop + run_pandas tool schema
  sandbox.py     # AST safety check + run code in a separate process with a timeout
  dataset.py     # CSV loading (10 MB limit) and the schema summary for the prompt
  providers.py   # provider config, demo-mode switch
  fake_llm.py    # FakeClient (tests) and DemoClient (scripted demo conversations)
app.py           # FastAPI routes: /api/sample, /api/upload, /api/ask, /api/status
static/          # the web UI (HTML, CSS, vanilla JS)
data/            # sample_sales.csv (made by scripts/make_sample.py)
tests/           # pytest, no network or API key needed
```

## How to extend

- **Allow another library**: add it to the `scope` dict in `analyst/sandbox.py` (`_execute`), mention it in `SYSTEM_PROMPT`, and add tests for anything it could misuse.
- **Add a second tool**, e.g. `export_chart`: add a schema next to `RUN_PANDAS_SCHEMA`, pass both in `tools=[...]`, and route by name in `AnalystAgent._run_tool`.
- **New demo conversation**: add `(keywords, [Code(...), answer_fn])` to `SAMPLE_SCRIPTS` in `analyst/fake_llm.py` and a suggestion to `SAMPLE_QUESTIONS`.

## Security note

The sandbox is meant for a local, single-user tool. The AST check and process isolation stop the obvious attacks (imports, file access, endless loops), but Python is hard to sandbox completely. For a public multi-user service, also run the code in a container or microVM with no network and no secrets in its environment.

## Run tests

```bash
pytest -q
```

New to Python? See **[LEARN.md](LEARN.md)**, which walks through this codebase in Laravel terms.

---

MIT © Nicholas Okoye
