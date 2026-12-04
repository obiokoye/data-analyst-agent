"""FastAPI web app: upload a CSV, ask questions, see the agent's code, tables and charts.

Run: uvicorn app:app --reload   (then open http://localhost:8000)
"""

from __future__ import annotations

import os
import secrets
from collections import OrderedDict
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from analyst import AnalystAgent
from analyst.dataset import DatasetError, load_csv, load_sample, schema
from analyst.fake_llm import SAMPLE_QUESTIONS
from analyst.providers import make_client

load_dotenv()
STATIC = Path(__file__).resolve().parent / "static"
MAX_SESSIONS = 50

app = FastAPI(title="Data Analyst Agent")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
llm = make_client()
if llm.demo:
    print("Demo mode: scripted AI replies (set GEMINI_API_KEY in .env for real answers)")

# In-memory sessions: one agent (dataset + chat history) per browser tab. Oldest evicted first.
sessions: OrderedDict[str, AnalystAgent] = OrderedDict()


class AskRequest(BaseModel):
    session_id: str
    question: str = Field(min_length=1, max_length=500)


def _start_session(df, name: str) -> dict:
    agent = AnalystAgent(client=llm.client, model=llm.model, df=df, dataset_name=name,
                         timeout=float(os.getenv("CODE_TIMEOUT", "15")))
    session_id = secrets.token_urlsafe(12)
    sessions[session_id] = agent
    while len(sessions) > MAX_SESSIONS:
        sessions.popitem(last=False)
    preview = df.head(8).astype(str).values.tolist()
    return {
        "session_id": session_id,
        "name": name,
        "rows": len(df),
        "columns": schema(df),
        "preview": {"columns": [str(c) for c in df.columns], "rows": preview},
        "suggestions": SAMPLE_QUESTIONS if name == "sample_sales.csv" else [
            "Summarise this dataset", "Which columns have missing values?", "Plot the first numeric column",
        ],
    }


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/status")
def status() -> dict:
    return {"demo": llm.demo, "provider": llm.provider, "model": llm.model}


@app.post("/api/sample")
def use_sample() -> dict:
    return _start_session(load_sample(), "sample_sales.csv")


@app.post("/api/upload")
async def upload(file: UploadFile = File(...)) -> dict:
    if not (file.filename or "").lower().endswith(".csv"):
        raise HTTPException(422, "Please upload a .csv file.")
    try:
        df = load_csv(await file.read())
    except DatasetError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _start_session(df, Path(file.filename or "data.csv").name)


@app.post("/api/ask")
def ask(req: AskRequest) -> dict:
    agent = sessions.get(req.session_id)
    if agent is None:
        raise HTTPException(404, "Session expired. Load a dataset again.")
    try:
        answer, steps = agent.ask(req.question.strip())
    except Exception as exc:  # provider/network errors: show them, don't crash
        raise HTTPException(502, f"The model call failed: {type(exc).__name__}: {exc}") from exc
    return {"answer": answer, "steps": [s.to_dict() for s in steps], "demo": llm.demo}
