"""Robust statistics for noisy benchmark data.

Benchmark results are noisy: background tasks, thermal throttling and driver
warm-up all move individual runs. The mean is pulled around by a single bad run,
so everything here uses the median and the median absolute deviation (MAD),
which ignore a minority of outliers.
"""

from __future__ import annotations

from collections.abc import Sequence
from statistics import median

# Scale factor that makes MAD comparable to a standard deviation
# for normally distributed data.
MAD_TO_SIGMA = 1.4826


def mad(values: Sequence[float]) -> float:
    """Median absolute deviation, scaled to be comparable to a standard deviation."""
    if not values:
        raise ValueError("mad() needs at least one value")
    m = median(values)
    return MAD_TO_SIGMA * median(abs(v - m) for v in values)


def robust_z(value: float, reference: Sequence[float]) -> float:
    """How many robust standard deviations `value` is from the median of `reference`.

    Returns 0.0 when the reference has no spread (all values identical) and the
    value equals the median, and +/-inf when it differs from a spread-free reference.
    """
    m = median(reference)
    s = mad(reference)
    if s == 0:
        if value == m:
            return 0.0
        return float("inf") if value > m else float("-inf")
    return (value - m) / s


def theil_sen_slope(xs: Sequence[float], ys: Sequence[float]) -> float:
    """Median of pairwise slopes: a trend estimate that tolerates outliers."""
    if len(xs) != len(ys):
        raise ValueError("xs and ys must have the same length")
    slopes = [
        (ys[j] - ys[i]) / (xs[j] - xs[i]) for i in range(len(xs)) for j in range(i + 1, len(xs)) if xs[j] != xs[i]
    ]
    if not slopes:
        return 0.0
    return median(slopes)
