"""Performance numbers for an account."""

from __future__ import annotations

import math
from typing import Optional, Sequence

import numpy as np


def max_drawdown(equity: Sequence[float]) -> float:
    """The worst fall from a peak, as a negative fraction (-0.25 = down 25%)."""
    e = np.asarray(equity, dtype=float)
    if len(e) == 0:
        return 0.0
    return float((e / np.maximum.accumulate(e) - 1.0).min())


def performance(equity: Sequence[float],
                benchmark: Optional[Sequence[float]] = None,
                risk_free: float = 0.0,
                periods_per_year: int = 252) -> dict:
    """Summarise a series of account values, one per period (normally a day).

    `benchmark` is the index over the same periods.  `risk_free` is the yearly
    return on cash, used for the Sharpe ratio.
    """
    e = np.asarray(equity, dtype=float)
    periods = len(e) - 1
    out = {
        "periods": max(periods, 0),
        "total_return": 0.0,
        "annual_return": 0.0,
        "volatility": 0.0,
        "sharpe": 0.0,
        "max_drawdown": max_drawdown(e),
        "best_period": 0.0,
        "worst_period": 0.0,
    }
    if periods < 1 or e[0] <= 0:
        return out

    returns = e[1:] / e[:-1] - 1.0
    out["total_return"] = float(e[-1] / e[0] - 1.0)
    years = periods / periods_per_year
    if e[-1] > 0:
        out["annual_return"] = float((e[-1] / e[0]) ** (1.0 / years) - 1.0)
    else:
        out["annual_return"] = -1.0
    out["best_period"] = float(returns.max())
    out["worst_period"] = float(returns.min())
    if periods > 1:
        spread = float(returns.std(ddof=1))
        out["volatility"] = spread * math.sqrt(periods_per_year)
        if spread > 0:
            excess = returns.mean() - risk_free / periods_per_year
            out["sharpe"] = float(excess / spread * math.sqrt(periods_per_year))

    if benchmark is not None:
        b = np.asarray(benchmark, dtype=float)
        if len(b) != len(e):
            raise ValueError("benchmark and equity must cover the same periods")
        out["benchmark_return"] = float(b[-1] / b[0] - 1.0)
        out["excess_return"] = out["total_return"] - out["benchmark_return"]
        bench_returns = b[1:] / b[:-1] - 1.0
        if periods > 1 and bench_returns.var() > 0:
            out["beta"] = float(np.cov(returns, bench_returns)[0, 1]
                                / bench_returns.var(ddof=1))
        else:
            out["beta"] = 0.0
    return out
