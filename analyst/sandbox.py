"""Run model-written pandas code with guardrails.

The model writes Python; we must never trust it. Two layers of defence:

1. Static check (validate_code): parse the code into an AST and reject imports,
   dunder access (`__class__`, `__import__` ...), dangerous built-ins
   (eval, exec, open ...), pandas/numpy functions that touch files, and paths to
   modules like os/sys/io that hide inside library internals.
2. Isolated run (run_code): execute in a separate process that
   - starts with a clean environment (no API keys or other secrets),
   - has memory and CPU limits (Linux/macOS), and
   - is killed after a timeout, so an endless loop can't freeze the app.

A blocklist can never be complete, so this is a local, single-user tool. Before
untrusted users or real data go near it, run the code in a container or microVM
with a read-only filesystem holding only the uploaded CSV and no network.
"""

from __future__ import annotations

import ast
import base64
import builtins
import io
import multiprocessing as mp
import os
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

import pandas as pd

BLOCKED_NAMES = {
    "eval", "exec", "compile", "open", "input", "globals", "locals", "vars",
    "getattr", "setattr", "delattr", "breakpoint", "help", "exit", "quit",
    "__import__", "memoryview", "type", "object", "super",
}
# pandas / numpy / matplotlib functions that read or write files, run shell, or eval strings,
# plus module names that let code reach os/sys through library internals (pd.io.common.os).
BLOCKED_ATTRS = {
    # pandas writers, and readers that don't start with read_
    "to_csv", "to_excel", "to_json", "to_html", "to_pickle", "to_parquet", "to_sql",
    "to_feather", "to_hdf", "to_stata", "to_clipboard", "to_latex", "to_markdown",
    "to_xml", "to_orc", "ExcelFile", "ExcelWriter", "HDFStore",
    # numpy file I/O
    "loadtxt", "genfromtxt", "fromfile", "fromregex", "load", "save", "savez",
    "savez_compressed", "savetxt", "tofile", "memmap", "DataSource",
    # matplotlib file I/O
    "savefig", "imsave", "imread",
    # string evaluation and shell access
    "eval", "query", "system", "popen",
    # doorways to the OS through library internals
    "io", "os", "sys", "subprocess", "environ", "builtins", "ctypes", "shutil", "pathlib",
    "lib", "testing", "compat", "util", "utils",
}
# Environment variables whose names contain any of these never reach the code process.
SECRET_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL", "AUTH", "DATABASE_URL")
MEMORY_LIMIT_MB = int(os.getenv("CODE_MEMORY_MB", "2048"))
SAFE_BUILTINS = {
    name: getattr(builtins, name)
    for name in (
        "abs", "all", "any", "bool", "dict", "enumerate", "filter", "float", "int", "len",
        "list", "map", "max", "min", "range", "round", "set", "sorted", "str", "sum",
        "tuple", "zip", "isinstance", "reversed", "print",
    )
}
# Charts match the dark web UI.
CHART_STYLE = {
    "figure.facecolor": "#131f42", "axes.facecolor": "#131f42", "savefig.facecolor": "#131f42",
    "axes.edgecolor": "#3a4a7e", "axes.labelcolor": "#c8d0e6", "text.color": "#e9edf6",
    "xtick.color": "#9aa6c4", "ytick.color": "#9aa6c4", "axes.titleweight": "bold",
    "axes.titlesize": 13, "axes.grid": True, "axes.grid.axis": "y", "grid.color": "#24346a", "grid.linewidth": 0.6,
    "axes.axisbelow": True, "axes.spines.top": False, "axes.spines.right": False, "font.size": 10,
}
MAX_ROWS = 50
MAX_CODE_CHARS = 4_000


class UnsafeCodeError(ValueError):
    """Raised when model-written code fails the static safety check."""


def validate_code(code: str) -> None:
    """Raise UnsafeCodeError if the code uses anything outside the allowed subset."""
    if len(code) > MAX_CODE_CHARS:
        raise UnsafeCodeError(f"code is longer than {MAX_CODE_CHARS} characters")
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise UnsafeCodeError(f"syntax error on line {exc.lineno}: {exc.msg}") from exc

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise UnsafeCodeError("imports are not allowed; pd, np and plt are already available")
        if isinstance(node, (ast.Global, ast.Nonlocal, ast.AsyncFunctionDef, ast.Await)):
            raise UnsafeCodeError(f"{type(node).__name__} is not allowed")
        if isinstance(node, ast.Name) and (node.id in BLOCKED_NAMES or node.id.startswith("__")):
            raise UnsafeCodeError(f"'{node.id}' is not allowed")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                raise UnsafeCodeError(f"private attribute '.{node.attr}' is not allowed")
            if node.attr in BLOCKED_ATTRS or node.attr.startswith("read_"):
                raise UnsafeCodeError(f"'.{node.attr}' is not allowed (no file, network or eval access)")


@dataclass
class RunResult:
    ok: bool
    text: str = ""                       # what the model sees
    table: dict[str, Any] | None = None  # {"columns": [...], "rows": [[...]]} for the UI
    chart_png: str | None = None         # base64 PNG for the UI
    error: str | None = None
    stdout: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def _to_table(value: Any) -> dict[str, Any] | None:
    if isinstance(value, pd.Series):
        value = value.to_frame()
    if not isinstance(value, pd.DataFrame):
        return None
    frame = value.head(MAX_ROWS)
    if isinstance(frame.index, pd.RangeIndex):
        frame = frame.reset_index(drop=True)
    else:
        frame = frame.rename_axis(frame.index.name or "").reset_index()
    rows = [[_cell(v) for v in row] for row in frame.itertuples(index=False)]
    return {"columns": [str(c) for c in frame.columns], "rows": rows, "total_rows": int(len(value))}


def _cell(v: Any) -> Any:
    """Make one value JSON-safe (NaN/NaT become None)."""
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, float):
        return round(v, 4)
    if isinstance(v, (int, str, bool)) or v is None:
        return v
    if hasattr(v, "item"):  # numpy scalar
        try:
            return _cell(v.item())
        except (ValueError, TypeError):
            pass
    return str(v)


def _describe(value: Any) -> str:
    """A compact text version of the result for the model to read."""
    if isinstance(value, (pd.DataFrame, pd.Series)):
        with pd.option_context("display.max_rows", 20, "display.max_columns", 12, "display.width", 120):
            return str(value.head(20)) + (f"\n... ({len(value)} rows total)" if len(value) > 20 else "")
    if hasattr(value, "item") and getattr(value, "ndim", 1) == 0:  # numpy scalar -> plain Python
        value = value.item()
    return repr(value)[:2000]


def _execute(code: str, df: pd.DataFrame) -> RunResult:
    """Runs inside the child process."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    plt.close("all")
    plt.rcParams.update(CHART_STYLE)
    printed = io.StringIO()
    scope: dict[str, Any] = {
        "__builtins__": {**SAFE_BUILTINS, "print": lambda *a, **k: print(*a, file=printed)},
        "df": df.copy(), "pd": pd, "np": np, "plt": plt,
    }
    try:
        exec(compile(code, "<analysis>", "exec"), scope)  # noqa: S102 - validated above
    except Exception as exc:  # report the error to the model so it can fix its code
        return RunResult(ok=False, error=f"{type(exc).__name__}: {exc}", stdout=printed.getvalue())

    chart = None
    if plt.get_fignums():
        fig = plt.gcf()
        fig.set_size_inches(7, 3.4)
        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=110)
        chart = base64.b64encode(buf.getvalue()).decode()
        plt.close("all")

    value = scope.get("result")
    text = _describe(value) if value is not None else "(no `result` variable set)"
    if printed.getvalue():
        text = printed.getvalue()[:1500] + "\n" + text
    if chart:
        text += "\n[chart rendered and shown to the user]"
    return RunResult(ok=True, text=text, table=_to_table(value), chart_png=chart, stdout=printed.getvalue())


def is_secret_env(name: str) -> bool:
    upper = name.upper()
    return any(marker in upper for marker in SECRET_MARKERS)


_env_lock = threading.Lock()


@contextmanager
def _secrets_hidden() -> Iterator[None]:
    """Temporarily remove secret env vars while a process starts, so it never inherits them.

    A new process copies the environment when it starts (on Linux it stays readable in
    /proc/self/environ), so clearing it inside the child alone is not enough.
    """
    with _env_lock:
        saved = {k: os.environ.pop(k) for k in list(os.environ) if is_secret_env(k)}
        try:
            yield
        finally:
            os.environ.update(saved)


def _apply_limits(timeout: float) -> None:
    """In the child: drop any secrets left in the environment, then cap memory and CPU."""
    for key in [k for k in os.environ if is_secret_env(k)]:
        del os.environ[key]
    try:
        import resource
    except ImportError:  # Windows: only the timeout applies (use a container in production)
        return
    limit = MEMORY_LIMIT_MB * 1024 * 1024
    for name in ("RLIMIT_AS", "RLIMIT_DATA"):  # macOS may refuse RLIMIT_AS
        res = getattr(resource, name, None)
        if res is None:
            continue
        try:
            resource.setrlimit(res, (limit, limit))
            break
        except (ValueError, OSError):
            continue
    cpu = int(timeout) + 2
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    except (ValueError, OSError):
        pass


def _child(conn: Any, code: str, df: pd.DataFrame, timeout: float) -> None:
    try:
        _apply_limits(timeout)
        conn.send(_execute(code, df))
    except MemoryError:
        conn.send(RunResult(ok=False, error=f"MemoryError: the code needed more than {MEMORY_LIMIT_MB} MB. "
                                            "Use fewer rows or columns, or aggregate first."))
    except Exception as exc:  # pragma: no cover - last-resort safety net
        conn.send(RunResult(ok=False, error=f"{type(exc).__name__}: {exc}"))
    finally:
        conn.close()


def _context() -> Any:
    """forkserver on Linux/macOS (fast after the first run, safe in a threaded web server);
    spawn on Windows. Both start a clean process that only receives the code and the DataFrame."""
    if "forkserver" in mp.get_all_start_methods():
        ctx = mp.get_context("forkserver")
        ctx.set_forkserver_preload(["pandas", "matplotlib.pyplot", "analyst.sandbox"])
        return ctx
    return mp.get_context("spawn")


def run_code(code: str, df: pd.DataFrame, timeout: float = 15.0) -> RunResult:
    """Validate, then execute in a child process with a timeout."""
    try:
        validate_code(code)
    except UnsafeCodeError as exc:
        return RunResult(ok=False, error=f"Blocked by safety check: {exc}")

    ctx = _context()
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_child, args=(child, code, df, timeout), daemon=True)
    with _secrets_hidden():  # the child (and the forkserver it comes from) never sees API keys
        proc.start()
    child.close()
    if parent.poll(timeout):
        try:
            result: RunResult = parent.recv()
        except EOFError:  # the process died without answering, e.g. stopped by a resource limit
            proc.join(1)
            return RunResult(ok=False, error="The code process was stopped by a resource limit "
                                             "(memory or CPU). Try a lighter approach.")
        proc.join(1)
        return result
    proc.kill()
    proc.join(1)
    return RunResult(ok=False, error=f"Timed out after {timeout:.0f}s (is there an endless loop?)")
