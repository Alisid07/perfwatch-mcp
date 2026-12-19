"""Loading benchmark results and finding regressions, anomalies and trends."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from statistics import median

from .stats import mad, robust_z, theil_sen_slope

# For each metric: True if a higher value is better.
HIGHER_IS_BETTER = {
    "avg_fps": True,
    "p1_low_fps": True,
    "p99_frametime_ms": False,
    "load_time_s": False,
}


@dataclass(frozen=True)
class Result:
    build: int
    benchmark: str
    gpu: str
    metric: str
    run: int
    value: float


def load_results(path: Path) -> list[Result]:
    """Read a results CSV with columns build, benchmark, gpu, metric, run, value."""
    required = {"build", "benchmark", "gpu", "metric", "run", "value"}
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path.name} is missing columns: {sorted(missing)}")
        rows = []
        for line_no, row in enumerate(reader, start=2):
            try:
                rows.append(
                    Result(
                        build=int(row["build"]),
                        benchmark=row["benchmark"].strip(),
                        gpu=row["gpu"].strip(),
                        metric=row["metric"].strip(),
                        run=int(row["run"]),
                        value=float(row["value"]),
                    )
                )
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{path.name}, line {line_no}: {exc}") from exc
    return rows


def _values(rows, build, benchmark, gpu, metric) -> list[float]:
    return [
        r.value for r in rows if r.build == build and r.benchmark == benchmark and r.gpu == gpu and r.metric == metric
    ]


def _keys(rows) -> list[tuple[str, str, str]]:
    return sorted({(r.benchmark, r.gpu, r.metric) for r in rows})


def summarize(rows: list[Result]) -> dict:
    """What is in the data: builds, benchmarks, GPUs, metrics and run counts."""
    return {
        "builds": sorted({r.build for r in rows}),
        "benchmarks": sorted({r.benchmark for r in rows}),
        "gpus": sorted({r.gpu for r in rows}),
        "metrics": sorted({r.metric for r in rows}),
        "rows": len(rows),
    }


def compare_builds(
    rows: list[Result],
    baseline: int,
    candidate: int,
    min_change_pct: float = 3.0,
    noise_k: float = 3.0,
) -> list[dict]:
    """Compare two builds for every benchmark/GPU/metric they share.

    A change is reported as a regression or improvement only if it is both
    (a) at least `min_change_pct` percent, and
    (b) larger than `noise_k` times the run-to-run noise of the baseline.
    Rule (b) stops noisy benchmarks from raising false alarms; rule (a) stops
    very stable benchmarks from flagging changes nobody would notice.
    """
    out = []
    for benchmark, gpu, metric in _keys(rows):
        base = _values(rows, baseline, benchmark, gpu, metric)
        cand = _values(rows, candidate, benchmark, gpu, metric)
        if not base or not cand:
            continue
        b_med, c_med = median(base), median(cand)
        noise = mad(base) if len(base) > 1 else 0.0
        delta = c_med - b_med
        change_pct = 100.0 * delta / b_med if b_med else 0.0
        higher_better = HIGHER_IS_BETTER.get(metric, True)
        worse = delta < 0 if higher_better else delta > 0
        significant = abs(change_pct) >= min_change_pct and abs(delta) > noise_k * noise
        if not significant:
            verdict = "no significant change"
        else:
            verdict = "regression" if worse else "improvement"
        out.append(
            {
                "benchmark": benchmark,
                "gpu": gpu,
                "metric": metric,
                "baseline_median": round(b_med, 3),
                "candidate_median": round(c_med, 3),
                "change_pct": round(change_pct, 2),
                "baseline_noise": round(noise, 3),
                "runs": {"baseline": len(base), "candidate": len(cand)},
                "verdict": verdict,
            }
        )
    order = {"regression": 0, "improvement": 1, "no significant change": 2}
    out.sort(key=lambda d: (order[d["verdict"]], -abs(d["change_pct"])))
    return out


def find_anomalies(
    rows: list[Result], build: int, z_threshold: float = 3.5, min_deviation_pct: float = 10.0
) -> list[dict]:
    """Single runs in `build` that sit far away from the other runs of the same test.

    Useful for spotting a flaky machine or one bad run before trusting a comparison.
    A run is flagged only if it is both `z_threshold` robust standard deviations
    away AND at least `min_deviation_pct` percent away from the other runs. With
    only a handful of runs the noise estimate is itself unstable and can be tiny,
    so the z-score alone flags ordinary wobble; the percentage floor prevents that.
    """
    out = []
    for benchmark, gpu, metric in _keys(rows):
        values = [
            r for r in rows if r.build == build and r.benchmark == benchmark and r.gpu == gpu and r.metric == metric
        ]
        if len(values) < 4:
            continue
        for r in values:
            others = [o.value for o in values if o is not r]
            z = robust_z(r.value, others)
            ref = median(others)
            deviation_pct = 100.0 * (r.value - ref) / ref if ref else 0.0
            if abs(z) >= z_threshold and abs(deviation_pct) >= min_deviation_pct:
                out.append(
                    {
                        "benchmark": benchmark,
                        "gpu": gpu,
                        "metric": metric,
                        "run": r.run,
                        "value": r.value,
                        "median_of_other_runs": round(ref, 3),
                        "deviation_pct": round(deviation_pct, 2),
                        "robust_z": round(z, 2) if abs(z) != float("inf") else str(z),
                    }
                )
    return out


def metric_trend(rows: list[Result], benchmark: str, gpu: str, metric: str) -> dict:
    """Median per build plus a Theil-Sen slope across builds."""
    builds = sorted({r.build for r in rows if (r.benchmark, r.gpu, r.metric) == (benchmark, gpu, metric)})
    if not builds:
        raise ValueError(f"No data for {benchmark} / {gpu} / {metric}")
    medians = [median(_values(rows, b, benchmark, gpu, metric)) for b in builds]
    slope = theil_sen_slope(builds, medians)
    higher_better = HIGHER_IS_BETTER.get(metric, True)
    rel = 100.0 * slope / medians[0] if medians[0] else 0.0
    if abs(rel) < 0.5:
        direction = "flat"
    else:
        direction = "improving" if (slope > 0) == higher_better else "degrading"
    return {
        "benchmark": benchmark,
        "gpu": gpu,
        "metric": metric,
        "per_build_median": {str(b): round(m, 3) for b, m in zip(builds, medians, strict=True)},
        "slope_per_build": round(slope, 4),
        "slope_pct_of_first_build": round(rel, 2),
        "direction": direction,
    }
