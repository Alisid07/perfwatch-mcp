# PerfWatch MCP

An [MCP](https://modelcontextprotocol.io) server that lets an AI assistant (Claude, Cursor, any MCP client) **triage benchmark results and test logs**: find real performance regressions between two builds, spot broken single runs, follow a metric's trend across builds, and link log errors to known issues.

The design goal is the one that matters most for AI-assisted analysis: **no plausible but wrong findings.** Every result comes with the numbers behind it, and anything inside the noise is reported as "no significant change" instead of being guessed at.

```text
# Triage: build 1003 vs baseline 1002

## Regressions
| Benchmark  | GPU   | Metric           | Baseline | Candidate | Change  | Noise  |
|------------|-------|------------------|----------|-----------|---------|--------|
| Harbor Run | GPU-B | p99_frametime_ms | 12.436   | 13.908    | +11.84% | ±0.377 |

## Suspicious single runs
- Neon Alley / GPU-A / avg_fps, run 4: 51.37 vs median 96.41 (-46.7%, robust z -44.68) – rerun before trusting this result

## Log errors
- ERROR ×3 (first at line 8): `telemetry upload timeout after <n> s` → known issue PL-214 (open)
- ERROR ×3 (first at line 29): `present queue stalled for <n> ms in <path>` → **new – not a known issue**
```

*(Output on the included sample data. The sample data is **synthetic**: made-up benchmarks and GPUs with two planted problems. See `scripts/make_sample_data.py`.)*

## Tools

| Tool | What it does |
|---|---|
| `list_data` | Lists result files and logs, and which builds, benchmarks, GPUs and metrics each results file contains. |
| `compare_builds` | Compares two builds on every benchmark/GPU/metric. Regressions first, each with medians, % change and baseline noise. |
| `find_anomalies` | Finds single runs that are far from the other runs of the same test: a flaky machine or a broken run. |
| `metric_trend` | Median per build plus a Theil–Sen slope: is this metric slowly getting worse? |
| `analyze_log` | Groups ERROR/FATAL/WARN lines by signature and links each group to a known issue, or marks it as new. |
| `triage` | One Markdown report combining all of the above, ready to paste into a ticket. |

## How it decides

**A change counts only if it is big enough *and* bigger than the noise.**
`compare_builds` uses the median of repeated runs (one bad run cannot move it) and the median absolute deviation (MAD) of the baseline as the noise estimate. A change is a regression only if it is at least 3% **and** more than 3× the baseline noise. The first rule stops very stable benchmarks from flagging changes nobody would notice; the second stops noisy benchmarks from raising false alarms. Whether "up" is good depends on the metric (FPS up is good, frame time up is bad).

**Single-run anomalies need a size floor too.**
With only 4–5 runs per test, the noise estimate itself is unstable and can be tiny, so a z-score alone flags ordinary wobble. On the sample data a pure z-score test flagged 12 runs; requiring at least 10% deviation as well leaves exactly the one broken run.

**Log errors are grouped by signature.**
Timestamps, numbers, hex addresses and file paths are replaced with placeholders, so `stalled for 25 ms in C:\…\scene_3.pak` and `stalled for 31 ms in C:\…\scene_7.pak` count as one problem. Each group is matched against `known_issues.json`; anything at ERROR level that matches nothing is listed as new.

**File access is confined.**
The server only reads files inside its data folder (`PERFWATCH_DATA_DIR`). Paths that try to leave it, such as `../../etc/passwd`, are refused with a clear error, and logs over 5 MB are rejected.

## Quick start

```bash
pip install git+https://github.com/Alisid07/perfwatch-mcp
```

**Claude Code**

```bash
claude mcp add perfwatch --env PERFWATCH_DATA_DIR=/path/to/your/data -- perfwatch-mcp
```

**Claude Desktop / Cursor** (`mcpServers` section of the config file)

```json
{
  "mcpServers": {
    "perfwatch": {
      "command": "perfwatch-mcp",
      "env": { "PERFWATCH_DATA_DIR": "/path/to/your/data" }
    }
  }
}
```

Then ask, for example: *"Compare build 1003 with 1002 and tell me which regressions are real."*

Leave `PERFWATCH_DATA_DIR` out to use the bundled sample data.

## Data format

`results.csv` – one row per run:

```csv
build,benchmark,gpu,metric,run,value
1003,Harbor Run,GPU-B,p99_frametime_ms,1,13.912
```

Known metrics: `avg_fps`, `p1_low_fps` (higher is better), `p99_frametime_ms`, `load_time_s` (lower is better). Other metric names are treated as higher-is-better.

`known_issues.json` – list of `{ "id", "title", "pattern" (regex), "status" }`.

## Development

```bash
pip install -e ".[dev]"
pytest          # 16 tests, including calls through the MCP protocol
ruff check .
python scripts/make_sample_data.py   # regenerate the synthetic sample data
```

CI runs lint and tests on Python 3.10–3.13.

## Limits and next steps

- Assumes repeated runs per build (5 in the sample). With a single run per build there is no noise estimate, and only the percentage rule applies.
- The thresholds (3%, 3× noise, 10%) are sensible defaults, not tuned on real lab data; all are tool parameters.
- Next: compare against a rolling baseline of the last N builds instead of one build, and bisect between two builds to find the first bad one.

## About

Built by Ali Sarmad with Claude Code as a coding assistant, to learn MCP server development on a problem close to performance-lab work. MIT licensed.
