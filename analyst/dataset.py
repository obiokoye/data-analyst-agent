"""Loading a CSV and summarising it for the model."""

from __future__ import annotations

import io
from pathlib import Path

import pandas as pd

SAMPLE_PATH = Path(__file__).resolve().parent.parent / "data" / "sample_sales.csv"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_ROWS = 200_000


class DatasetError(ValueError):
    pass


def load_csv(raw: bytes) -> pd.DataFrame:
    """Parse uploaded bytes into a DataFrame, parsing obvious date columns."""
    if len(raw) > MAX_UPLOAD_BYTES:
        raise DatasetError("File is larger than 10 MB.")
    try:
        df = pd.read_csv(io.BytesIO(raw))
    except (pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError) as exc:
        raise DatasetError(f"Could not read that file as CSV: {exc}") from exc
    if df.empty or len(df.columns) == 0:
        raise DatasetError("The CSV has no rows.")
    if len(df) > MAX_ROWS:
        raise DatasetError(f"The CSV has more than {MAX_ROWS:,} rows.")
    df.columns = [str(c).strip() for c in df.columns]
    for col in df.columns:
        is_text = pd.api.types.is_object_dtype(df[col]) or pd.api.types.is_string_dtype(df[col])
        if is_text and ("date" in col.lower() or "time" in col.lower()):
            parsed = pd.to_datetime(df[col], errors="coerce", format="mixed")
            if parsed.notna().mean() > 0.9:
                df[col] = parsed
    return df


def load_sample() -> pd.DataFrame:
    return load_csv(SAMPLE_PATH.read_bytes())


def schema(df: pd.DataFrame) -> list[dict[str, str]]:
    return [{"name": str(c), "dtype": str(t)} for c, t in df.dtypes.items()]


def describe_for_model(df: pd.DataFrame, name: str) -> str:
    """The dataset context we put in the system prompt: schema + a few rows."""
    cols = "\n".join(f"- {c['name']} ({c['dtype']})" for c in schema(df))
    with pd.option_context("display.max_columns", 20, "display.width", 140):
        head = df.head(5).to_string(index=False)
    return f"Dataset '{name}': {len(df):,} rows, {len(df.columns)} columns.\nColumns:\n{cols}\nFirst rows:\n{head}"
