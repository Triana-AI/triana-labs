"""Helpers shared by the step 8 correction tests (SPEC section 12). Not a test module."""

from __future__ import annotations

import math

# Student's t, two-sided 95%, degrees of freedom 1 to 30 (SPEC section 10, step 3). 1.96 above.
T_TABLE = [
    12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
    2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,
]  # fmt: skip


def t_value(df: int) -> float:
    return T_TABLE[df - 1] if df <= 30 else 1.96


def half_width(ds: list[float]) -> float:
    """`t * sd / sqrt(m)` of the paired differences `ds` (sample sd, m - 1 degrees of freedom)."""
    m = len(ds)
    mean = sum(ds) / m
    sd = math.sqrt(sum((d - mean) ** 2 for d in ds) / (m - 1))
    return t_value(m - 1) * sd / math.sqrt(m)
