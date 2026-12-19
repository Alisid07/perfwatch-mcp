import asyncio
import json
from pathlib import Path

import pytest

from perfwatch import server
from perfwatch.logs import analyze_log, signature
from perfwatch.results import Result, compare_builds, find_anomalies, metric_trend
from perfwatch.stats import mad, robust_z, theil_sen_slope

DATA = Path(__file__).resolve().parents[1] / "data"


def make(build, bench, gpu, metric, values):
    return [Result(build, bench, gpu, metric, i + 1, v) for i, v in enumerate(values)]


# ── statistics ────────────────────────────────────────────────


def test_mad_ignores_single_outlier():
    assert mad([10, 10.1, 9.9, 10, 500]) == pytest.approx(0.14826, rel=1e-3)


def test_robust_z_handles_zero_spread():
    assert robust_z(5, [5, 5, 5]) == 0.0
    assert robust_z(6, [5, 5, 5]) == float("inf")


def test_theil_sen_resists_outlier():
    xs = [1, 2, 3, 4, 5, 6]
    ys = [2, 4, 6, 8, 100, 12]
    assert theil_sen_slope(xs, ys) == pytest.approx(2.0)


# ── build comparison ──────────────────────────────────────────


def test_regression_detected_for_lower_is_better_metric():
    rows = make(1, "A", "G", "p99_frametime_ms", [10.0, 10.1, 9.9, 10.0, 10.05])
    rows += make(2, "A", "G", "p99_frametime_ms", [11.2, 11.3, 11.1, 11.2, 11.25])
    (r,) = compare_builds(rows, 1, 2)
    assert r["verdict"] == "regression"
    assert r["change_pct"] == pytest.approx(12.0, abs=0.1)


def test_fps_drop_is_regression_and_rise_is_improvement():
    rows = make(1, "A", "G", "avg_fps", [100, 101, 99, 100, 100])
    rows += make(2, "A", "G", "avg_fps", [90, 91, 89, 90, 90])
    rows += make(3, "A", "G", "avg_fps", [110, 111, 109, 110, 110])
    assert compare_builds(rows, 1, 2)[0]["verdict"] == "regression"
    assert compare_builds(rows, 1, 3)[0]["verdict"] == "improvement"


def test_noisy_benchmark_does_not_raise_false_alarm():
    # 4% median change, but the baseline itself swings by ~8%: not significant.
    rows = make(1, "A", "G", "avg_fps", [100, 92, 108, 95, 105])
    rows += make(2, "A", "G", "avg_fps", [96, 90, 104, 94, 99])
    assert compare_builds(rows, 1, 2)[0]["verdict"] == "no significant change"


def test_single_bad_run_does_not_create_regression():
    rows = make(1, "A", "G", "avg_fps", [100, 101, 99, 100, 100])
    rows += make(2, "A", "G", "avg_fps", [100, 101, 50, 100, 99])
    assert compare_builds(rows, 1, 2)[0]["verdict"] == "no significant change"


def test_tiny_change_on_stable_benchmark_is_ignored():
    rows = make(1, "A", "G", "avg_fps", [100.0, 100.0, 100.0, 100.0])
    rows += make(2, "A", "G", "avg_fps", [99.0, 99.0, 99.0, 99.0])
    assert compare_builds(rows, 1, 2)[0]["verdict"] == "no significant change"


# ── anomalies and trends ──────────────────────────────────────


def test_anomaly_flags_broken_run_only():
    rows = make(1, "A", "G", "avg_fps", [100, 101, 99, 100.5, 55])
    found = find_anomalies(rows, 1)
    assert [a["run"] for a in found] == [5]


def test_ordinary_wobble_is_not_an_anomaly():
    rows = make(1, "A", "G", "avg_fps", [100, 100.1, 99.9, 100, 103])
    assert find_anomalies(rows, 1) == []


def test_trend_direction():
    rows = []
    for build, v in zip([1, 2, 3, 4], [10.0, 10.5, 11.0, 11.5], strict=True):
        rows += make(build, "A", "G", "p99_frametime_ms", [v, v, v])
    assert metric_trend(rows, "A", "G", "p99_frametime_ms")["direction"] == "degrading"


# ── logs ──────────────────────────────────────────────────────


def test_signature_groups_variable_parts():
    a = signature("2026-12-18T10:00:01.000 present stalled 25 ms at 0xdeadbeef in C:\\x\\y.pak")
    b = signature("2026-12-18T11:22:33.000 present stalled 31 ms at 0x1234 in C:\\x\\z.pak")
    assert a == b


def test_analyze_log_links_known_issue_and_flags_new_error():
    import re

    issues = [
        {"id": "X-1", "title": "Upload timeout", "pattern": "upload.*timeout", "_re": re.compile("upload.*timeout")}
    ]
    text = "INFO ok\nERROR upload timeout after 30 s\nERROR upload timeout after 41 s\nFATAL device lost 7\n"
    out = analyze_log(text, issues)
    assert out["totals"] == {"FATAL": 1, "ERROR": 2, "WARN": 0}
    assert out["groups"][0]["level"] == "FATAL"
    assert out["groups"][1]["known_issue"]["id"] == "X-1"
    assert out["new_errors"] == ["device lost <n>"]


# ── server and MCP protocol ───────────────────────────────────


@pytest.fixture(autouse=True)
def sample_data(monkeypatch):
    monkeypatch.setenv("PERFWATCH_DATA_DIR", str(DATA))


def test_paths_outside_data_folder_are_refused(tmp_path):
    with pytest.raises(ValueError, match="outside"):
        server.safe_path("../pyproject.toml")
    with pytest.raises(ValueError, match="outside"):
        server.safe_path(str(tmp_path / "x.csv"))


def test_sample_data_finds_the_planted_problems():
    cmp = server.compare_builds("results.csv", 1002, 1003)
    assert [(r["benchmark"], r["gpu"], r["metric"]) for r in cmp["regressions"]] == [
        ("Harbor Run", "GPU-B", "p99_frametime_ms")
    ]
    anomalies = server.find_anomalies("results.csv", 1003)["anomalies"]
    assert [(a["benchmark"], a["gpu"], a["run"]) for a in anomalies] == [("Neon Alley", "GPU-A", 4)]
    report = server.triage("results.csv", 1002, 1003, "logs/build_1003_harbor_run.log")
    assert "Harbor Run" in report and "PL-214" in report and "new – not a known issue" in report


def test_tools_over_mcp_protocol():
    from mcp.client import Client

    async def run():
        async with Client(server.mcp) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            result = await client.call_tool(
                "compare_builds", {"file": "results.csv", "baseline": 1002, "candidate": 1003}
            )
            bad = await client.call_tool("analyze_log", {"file": "../../etc/passwd"})
            return tools, result, bad

    tools, result, bad = asyncio.run(run())
    assert tools == {"list_data", "compare_builds", "find_anomalies", "metric_trend", "analyze_log", "triage"}
    assert not result.is_error
    payload = json.loads(result.content[0].text)
    assert payload["regressions"][0]["benchmark"] == "Harbor Run"
    assert bad.is_error
    assert "outside the data folder" in bad.content[0].text
