"""The sandbox is the security boundary: model-written code must not escape it."""

from __future__ import annotations

import os
import sys

import pandas as pd
import pytest

import analyst.sandbox as sandbox
from analyst.sandbox import UnsafeCodeError, is_secret_env, run_code, validate_code

DF = pd.DataFrame({"region": ["Lagos", "Abuja", "Lagos"], "revenue": [100, 50, 25]})


@pytest.mark.parametrize("code", [
    "import os",
    "from pathlib import Path",
    "open('/etc/passwd').read()",
    "eval('1+1')",
    "exec('x=1')",
    "df.__class__.__bases__",
    "().__class__.__subclasses__()",
    "getattr(df, 'to_csv')('x.csv')",
    "df.to_csv('stolen.csv')",
    "pd.read_csv('/etc/passwd')",
    "df.query('revenue > 1')",
    "plt.savefig('/tmp/x.png')",
    "__import__('os').system('ls')",
    # numpy / matplotlib file readers (found in review: np.loadtxt could read /etc/passwd)
    "np.loadtxt('/etc/passwd', dtype=str)",
    "np.genfromtxt('/etc/passwd', dtype=str)",
    "np.fromfile('/etc/hostname')",
    "np.load('x.npy')",
    "plt.imread('/etc/passwd')",
    "pd.ExcelFile('/etc/passwd')",
    # reaching os through library internals
    "pd.io.common.os.environ",
    "np.lib.format",
    "pd.compat.os",
])
def test_validate_blocks_dangerous_code(code):
    with pytest.raises(UnsafeCodeError):
        validate_code(code)


def test_validate_allows_normal_pandas():
    validate_code('result = df.groupby("region")["revenue"].sum().sort_values(ascending=False)')


def test_run_returns_table():
    res = run_code('result = df.groupby("region")["revenue"].sum()', DF)
    assert res.ok
    assert res.table == {"columns": ["region", "revenue"], "rows": [["Abuja", 50], ["Lagos", 125]], "total_rows": 2}
    assert "Lagos" in res.text


def test_run_scalar_result_is_plain_number():
    res = run_code("result = df['revenue'].sum()", DF)
    assert res.ok and res.text == "175"


def test_run_reports_errors_for_self_correction():
    res = run_code("result = df['Revenue'].sum()", DF)
    assert not res.ok
    assert "KeyError" in (res.error or "")


def test_run_blocked_code_never_executes():
    res = run_code("import os", DF)
    assert not res.ok and res.error and res.error.startswith("Blocked by safety check")


def test_run_captures_chart():
    res = run_code("result = df['revenue']\nresult.plot(kind='bar')", DF)
    assert res.ok and res.chart_png and len(res.chart_png) > 1000


def test_run_times_out_endless_loop():
    res = run_code("while True:\n    pass", DF, timeout=1.5)
    assert not res.ok and "Timed out" in (res.error or "")


def test_run_does_not_mutate_original_dataframe():
    run_code("df['revenue'] = 0\nresult = 1", DF)
    assert DF["revenue"].tolist() == [100, 50, 25]


def test_nan_values_are_json_safe():
    res = run_code("result = pd.DataFrame({'a': [1.0, None]})", DF)
    assert res.table and res.table["rows"] == [[1.0], [None]]


def test_secret_env_names_are_detected():
    for name in ["GEMINI_API_KEY", "GROQ_API_KEY", "GITHUB_TOKEN", "DB_PASSWORD", "AWS_SECRET_ACCESS_KEY"]:
        assert is_secret_env(name)
    assert not is_secret_env("PATH") and not is_secret_env("LLM_PROVIDER")


def test_code_process_never_sees_api_keys(monkeypatch):
    """Even if a future blocklist bypass reaches os.environ, the key is not there."""
    monkeypatch.setenv("GEMINI_API_KEY", "test-secret-value")
    monkeypatch.setattr(sandbox, "validate_code", lambda code: None)  # simulate a bypass
    res = run_code('result = str(pd.io.common.os.environ.get("GEMINI_API_KEY"))', DF)
    assert res.ok and "test-secret-value" not in res.text
    assert os.environ["GEMINI_API_KEY"] == "test-secret-value"  # the app itself keeps it


@pytest.mark.skipif(sys.platform == "win32", reason="memory limits use the Unix resource module")
def test_memory_hungry_code_fails_cleanly():
    res = run_code("result = np.ones((30000, 30000)).sum()", DF)  # ~7 GB, over the 2 GB cap
    assert not res.ok and "MemoryError" in (res.error or "")
