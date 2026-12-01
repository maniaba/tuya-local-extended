"""Bounded retry delays with downward jitter at the configured ceiling."""

from collections.abc import Callable
from random import uniform


def retry_delay(
    failures: int,
    minimum: int,
    maximum: int,
    *,
    jitter: Callable[[float, float], float] = uniform,
) -> float:
    """Keep retry delays within the configured interval."""
    limit = min(maximum, minimum * 2 ** min(failures, 16))
    return jitter(max(minimum, limit * 0.8), limit)
