"""Generate the SYNTHETIC sample data in data/ (fixed seed, so it is reproducible).

Nothing here is real measurement data. Benchmarks and GPUs are made-up names.
Build 1003 contains two deliberate problems for the demo:
  * 'Harbor Run' gets 12% worse 99th-percentile frame times on GPU-B,
  * one run of 'Neon Alley' on GPU-A is a broken outlier.
"""

import csv
import json
import random
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
random.seed(42)

BENCHMARKS = {"Harbor Run": 142.0, "Neon Alley": 96.0, "Frost Peak": 118.0, "Dust Canyon": 74.0}
GPUS = {"GPU-A": 1.0, "GPU-B": 0.82}
BUILDS = [1000, 1001, 1002, 1003]
RUNS = 5


def rows():
    for build in BUILDS:
        for bench, base_fps in BENCHMARKS.items():
            for gpu, scale in GPUS.items():
                for run in range(1, RUNS + 1):
                    fps = base_fps * scale * random.gauss(1.0, 0.012)
                    p99 = 1000.0 / fps * 1.45 * random.gauss(1.0, 0.015)
                    if build == 1003 and bench == "Harbor Run" and gpu == "GPU-B":
                        p99 *= 1.12
                        fps *= 0.985
                    if build == 1003 and bench == "Neon Alley" and gpu == "GPU-A" and run == 4:
                        fps *= 0.55
                    yield build, bench, gpu, "avg_fps", run, round(fps, 2)
                    yield build, bench, gpu, "p99_frametime_ms", run, round(p99, 3)


def main():
    DATA.mkdir(exist_ok=True)
    with (DATA / "results.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["build", "benchmark", "gpu", "metric", "run", "value"])
        w.writerows(rows())

    issues = [
        {
            "id": "PL-101",
            "title": "Shader cache warm-up stall on first launch",
            "pattern": r"shader cache miss",
            "status": "known, won't fix",
        },
        {
            "id": "PL-214",
            "title": "Telemetry upload timeout in lab network",
            "pattern": r"telemetry.*timeout",
            "status": "open",
        },
        {
            "id": "PL-233",
            "title": "Overlay hook fails on headless runners",
            "pattern": r"overlay hook",
            "status": "fixed in 1002",
        },
    ]
    (DATA / "known_issues.json").write_text(json.dumps(issues, indent=2) + "\n", encoding="utf-8")

    log = []
    t = 0
    for i in range(40):
        t += 1
        log.append(f"2026-12-18T10:{t // 60:02d}:{t % 60:02d}.000 INFO frame {i * 600} ok")
        if i % 7 == 0:
            log.append(
                f"2026-12-18T10:{t // 60:02d}:{t % 60:02d}.120 WARN shader cache miss for pipeline 0x{random.randrange(16**6):06x}"
            )
        if i % 13 == 5:
            log.append(
                f"2026-12-18T10:{t // 60:02d}:{t % 60:02d}.300 ERROR telemetry upload timeout after {random.randint(30, 60)} s"
            )
        if i in (21, 22, 30):
            log.append(
                f"2026-12-18T10:{t // 60:02d}:{t % 60:02d}.450 ERROR present queue stalled for {random.randint(18, 40)} ms "
                f"in C:\\bench\\harbor_run\\scene_{random.randint(1, 9)}.pak"
            )
    log.append("2026-12-18T10:59:59.999 INFO run finished")
    (DATA / "logs").mkdir(exist_ok=True)
    (DATA / "logs" / "build_1003_harbor_run.log").write_text("\n".join(log) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
