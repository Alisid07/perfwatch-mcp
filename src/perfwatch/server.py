"""PerfWatch MCP server: lets an AI assistant triage benchmark results and test logs.

All file access is confined to one data folder (PERFWATCH_DATA_DIR), so a
model cannot be talked into reading anything else on the machine.
"""

from __future__ import annotations

import functools
import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import __version__
from .logs import analyze_log as _analyze_log
from .logs import load_known_issues
from .results import compare_builds as _compare_builds
from .results import find_anomalies as _find_anomalies
from .results import load_results, summarize
from .results import metric_trend as _metric_trend

MAX_LOG_BYTES = 5 * 1024 * 1024
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def data_dir() -> Path:
    return Path(os.environ.get("PERFWATCH_DATA_DIR", DEFAULT_DATA_DIR)).resolve()


def safe_path(name: str) -> Path:
    """Resolve `name` inside the data folder and refuse anything outside it."""
    root = data_dir()
    path = (root / name).resolve()
    if path != root and root not in path.parents:
        raise ValueError(f"'{name}' is outside the data folder")
    if not path.is_file():
        raise ValueError(f"'{name}' does not exist in the data folder")
    return path


def _results(file: str):
    return load_results(safe_path(file))


def _known_issues():
    path = data_dir() / "known_issues.json"
    return load_known_issues(path) if path.is_file() else []


def user_errors(fn):
    """Report bad input (unknown file, wrong build, path outside the data folder) as a
    normal tool error the model can read and correct, not as a server crash."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    return wrapper


mcp = MCPServer(
    name="perfwatch",
    version=__version__,
    instructions=(
        "Tools for triaging GPU/game benchmark results and test logs. "
        "Start with list_data, then compare_builds or triage. "
        "Every finding includes the numbers behind it: quote them, and say "
        "'no significant change' rather than guessing when the data is too noisy."
    ),
)


@mcp.tool()
@user_errors
def list_data() -> dict:
    """List the result files and logs available, and what each results file contains."""
    root = data_dir()
    files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
    summaries = {}
    for f in files:
        if f.endswith(".csv"):
            try:
                summaries[f] = summarize(_results(f))
            except ValueError as exc:
                summaries[f] = {"error": str(exc)}
    return {"data_dir": str(root), "files": files, "results": summaries}


@mcp.tool()
@user_errors
def compare_builds(file: str, baseline: int, candidate: int, min_change_pct: float = 3.0, noise_k: float = 3.0) -> dict:
    """Compare two builds on every benchmark, GPU and metric they share.

    A change counts only if it is at least `min_change_pct` percent AND larger than
    `noise_k` times the baseline's run-to-run noise (MAD). Regressions are listed first.
    """
    rows = _compare_builds(_results(file), baseline, candidate, min_change_pct, noise_k)
    return {
        "baseline": baseline,
        "candidate": candidate,
        "regressions": [r for r in rows if r["verdict"] == "regression"],
        "improvements": [r for r in rows if r["verdict"] == "improvement"],
        "unchanged": len([r for r in rows if r["verdict"] == "no significant change"]),
    }


@mcp.tool()
@user_errors
def find_anomalies(file: str, build: int, z_threshold: float = 3.5, min_deviation_pct: float = 10.0) -> dict:
    """Find single runs in a build that are far from the other runs of the same test.

    Flags a run only if it is `z_threshold` robust standard deviations away AND at least
    `min_deviation_pct` percent away from the median of the other runs.
    """
    return {"build": build, "anomalies": _find_anomalies(_results(file), build, z_threshold, min_deviation_pct)}


@mcp.tool()
@user_errors
def metric_trend(file: str, benchmark: str, gpu: str, metric: str) -> dict:
    """Median per build and a Theil-Sen trend for one benchmark, GPU and metric."""
    return _metric_trend(_results(file), benchmark, gpu, metric)


@mcp.tool()
@user_errors
def analyze_log(file: str, top: int = 10) -> dict:
    """Group ERROR/FATAL/WARN lines in a log by signature and link them to known issues."""
    path = safe_path(file)
    if path.stat().st_size > MAX_LOG_BYTES:
        raise ValueError(f"'{file}' is larger than {MAX_LOG_BYTES // (1024 * 1024)} MB")
    return _analyze_log(path.read_text(encoding="utf-8", errors="replace"), _known_issues(), top)


@mcp.tool()
@user_errors
def triage(results_file: str, baseline: int, candidate: int, log_file: str | None = None) -> str:
    """One Markdown report: regressions, suspicious runs and new log errors, each with its evidence."""
    rows = _results(results_file)
    cmp = _compare_builds(rows, baseline, candidate)
    regressions = [r for r in cmp if r["verdict"] == "regression"]
    anomalies = _find_anomalies(rows, candidate)

    lines = [f"# Triage: build {candidate} vs baseline {baseline}", ""]
    lines.append("## Regressions")
    if regressions:
        lines.append("| Benchmark | GPU | Metric | Baseline | Candidate | Change | Noise |")
        lines.append("|---|---|---|---|---|---|---|")
        for r in regressions:
            lines.append(
                f"| {r['benchmark']} | {r['gpu']} | {r['metric']} | {r['baseline_median']} | "
                f"{r['candidate_median']} | {r['change_pct']:+.2f}% | ±{r['baseline_noise']} |"
            )
    else:
        lines.append("None above the noise threshold.")
    lines += ["", "## Suspicious single runs"]
    if anomalies:
        for a in anomalies:
            lines.append(
                f"- {a['benchmark']} / {a['gpu']} / {a['metric']}, run {a['run']}: "
                f"{a['value']} vs median {a['median_of_other_runs']} ({a['deviation_pct']:+.1f}%, robust z {a['robust_z']}) – "
                "rerun before trusting this result"
            )
    else:
        lines.append("None.")
    if log_file:
        log = analyze_log(log_file)
        lines += ["", "## Log errors"]
        for g in log["groups"]:
            if g["level"] == "WARN":
                continue
            issue = g["known_issue"]
            tag = (
                f"known issue {issue['id']} ({issue['status']}): {issue['title']}"
                if issue
                else "**new – not a known issue**"
            )
            lines.append(f"- {g['level']} ×{g['count']} (first at line {g['first_line']}): `{g['signature']}` → {tag}")
    lines += ["", "_Medians over repeated runs; a change counts only if ≥3% and > 3× baseline noise._"]
    return "\n".join(lines)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
