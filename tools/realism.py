"""Does the simulated market behave like a real one?

    python tools/realism.py                 # 12 markets of 10 years each
    python tools/realism.py --seeds 30 --years 20

Real stock markets have well-known habits: calm and stormy stretches, more
extreme days than a bell curve allows, stocks that move together more when
the market is falling.  This script simulates many markets, measures those
habits, and prints them next to the same figures measured on real stocks
(`REFERENCE` in marketsim/presets.py, written by tools/calibrate.py).

It changes nothing; it is the yardstick used when tuning the engine.
"""

from __future__ import annotations

import argparse
import math
import os
import pathlib
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from marketsim import TRADING_DAYS, Market  # noqa: E402
from marketsim import presets  # noqa: E402


# ------------------------------------------------------------- measurements

def autocorrelation(x: np.ndarray, lag: int) -> float:
    x = x - x.mean()
    return float((x[lag:] * x[:-lag]).sum() / (x * x).sum())


def excess_kurtosis(x: np.ndarray) -> float:
    """0 for a bell curve; higher means more extreme days."""
    x = x - x.mean()
    return float((x ** 4).mean() / (x ** 2).mean() ** 2 - 3.0)


def skewness(x: np.ndarray) -> float:
    x = x - x.mean()
    return float((x ** 3).mean() / (x ** 2).mean() ** 1.5)


def max_drawdown(log_returns: np.ndarray) -> float:
    """The largest fall from a peak, as a fraction (0.3 = fell 30%)."""
    path = np.concatenate(([0.0], np.cumsum(log_returns)))
    return float(1.0 - np.exp((path - np.maximum.accumulate(path)).min()))


def pair_correlation(returns: np.ndarray) -> float:
    corr = np.corrcoef(returns, rowvar=False)
    return float(corr[np.triu_indices_from(corr, k=1)].mean())


def measure(stocks: np.ndarray, index: np.ndarray) -> dict:
    """The habits of one market.  `stocks` is (days, companies) of daily log
    returns and `index` the same for the index."""
    year = math.sqrt(TRADING_DAYS)
    size = np.abs(index)
    # Split the days into a calm half and a stormy half by recent index moves.
    recent = np.sqrt(np.convolve(index ** 2, np.ones(60) / 60, mode="same"))
    stormy = recent > np.median(recent)
    years = len(index) // TRADING_DAYS
    yearly = np.array([index[k * TRADING_DAYS:(k + 1) * TRADING_DAYS].sum() for k in range(years)])
    per_stock = lambda f: float(np.mean([f(stocks[:, i]) for i in range(stocks.shape[1])]))  # noqa: E731
    return {
        "index_vol": float(index.std() * year),
        "index_kurtosis": excess_kurtosis(index),
        "index_skew": skewness(index),
        "index_calm_then_calm_1": autocorrelation(size, 1),
        "index_calm_then_calm_20": autocorrelation(size, 20),
        "index_falls_then_storms": float(np.corrcoef(index[:-1], size[1:])[0, 1]),
        "index_trend_1": autocorrelation(index, 1),
        "index_extreme_days": float((np.abs(index - index.mean()) > 3 * index.std()).mean() * TRADING_DAYS),
        "index_worst_day": float(index.min()),
        "index_drawdown_10y": max_drawdown(index[:10 * TRADING_DAYS]),
        "index_up_years": float((yearly > 0).mean()) if years else float("nan"),
        "index_year_return": float(np.expm1(yearly).mean()) if years else float("nan"),
        "pair_correlation": pair_correlation(stocks),
        "pair_correlation_calm": pair_correlation(stocks[~stormy]),
        "pair_correlation_stormy": pair_correlation(stocks[stormy]),
        "stock_vol": float((stocks.std(axis=0) * year).mean()),
        "stock_kurtosis": float(np.median([excess_kurtosis(stocks[:, i]) for i in range(stocks.shape[1])])),
        "stock_calm_then_calm_1": per_stock(lambda x: autocorrelation(np.abs(x), 1)),
        "stock_calm_then_calm_20": per_stock(lambda x: autocorrelation(np.abs(x), 20)),
        "stock_big_days": float((np.abs(stocks) > 0.05).mean() * TRADING_DAYS),
        "stock_drawdown_10y": float(np.median([max_drawdown(stocks[:10 * TRADING_DAYS, i])
                                               for i in range(stocks.shape[1])])),
    }


# (key, what it means in plain words, how close counts as a match, how to print)
ROWS = [
    ("index_vol", "Index: how much it moves in a year", 0.15, "pct"),
    ("index_year_return", "Index: average yearly return", None, "pct"),
    ("index_up_years", "Index: share of years that end higher", 0.15, "pct"),
    ("index_drawdown_10y", "Index: deepest fall within 10 years", 0.30, "pct"),
    ("index_worst_day", "Index: worst single day", None, "pct"),
    ("index_extreme_days", "Index: extreme days per year (beyond 3 sd)", 0.35, "num"),
    ("index_kurtosis", "Index: fat tails (0 = bell curve)", 0.50, "num"),
    ("index_skew", "Index: lean towards sharp falls (negative)", None, "num"),
    ("index_calm_then_calm_1", "Index: big day follows big day (next day)", 0.35, "num"),
    ("index_calm_then_calm_20", "Index: ... and still a month later", 0.50, "num"),
    ("index_falls_then_storms", "Index: falls bring turbulence (negative)", None, "num"),
    ("index_trend_1", "Index: yesterday predicts today (near 0)", None, "num"),
    ("pair_correlation", "Stocks: how much two stocks move together", 0.15, "num"),
    ("pair_correlation_calm", "Stocks: ... in calm times", 0.35, "num"),
    ("pair_correlation_stormy", "Stocks: ... in stormy times", 0.25, "num"),
    ("stock_vol", "Stocks: how much one moves in a year", 0.10, "pct"),
    ("stock_big_days", "Stocks: days a year with a move over 5%", 0.35, "num"),
    ("stock_kurtosis", "Stocks: fat tails (0 = bell curve)", 0.50, "num"),
    ("stock_calm_then_calm_1", "Stocks: big day follows big day", 0.35, "num"),
    ("stock_calm_then_calm_20", "Stocks: ... and still a month later", 0.50, "num"),
    ("stock_drawdown_10y", "Stocks: deepest fall within 10 years", 0.30, "pct"),
]


# One market has only nine or ten whole years, so its share of up years moves
# in steps of a tenth and the middle market jumps about from one batch to the
# next.  For these the average over all the markets is the steadier figure.
AVERAGED = {"index_up_years", "index_year_return"}


def simulate(seed: int, years: int) -> tuple[np.ndarray, np.ndarray]:
    market = Market(seed=seed, warmup_days=years * TRADING_DAYS)
    closes = np.column_stack([market.bars(t, "1d").close for t in market.tickers])
    index = market.bars(market.index_symbol, "1d").close
    # The real figures are for prices with dividends counted back in, so the
    # simulated ones are too: a dividend is part of that day's return.
    paid = np.zeros_like(closes)
    for event in market.events:
        if event.kind == "dividend":
            paid[event.day, market.tickers.index(event.symbol)] = event.detail["amount"]
    returns = np.log((closes[1:] + paid[1:]) / closes[:-1])
    return returns, np.diff(np.log(index))


def one_market(job: tuple) -> dict:
    return measure(*simulate(*job))


def show(value: float, style: str) -> str:
    if value != value:
        return "     -"
    return f"{value * 100:6.1f}%" if style == "pct" else f"{value:7.2f}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare the simulated market with real ones.")
    parser.add_argument("--seeds", type=int, default=12, help="how many markets to simulate")
    parser.add_argument("--years", type=int, default=10, help="length of each, in years")
    parser.add_argument("--first-seed", type=int, default=1000)
    parser.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 1),
                        help="how many markets to simulate at the same time")
    args = parser.parse_args()

    reference = getattr(presets, "REFERENCE", {})
    began = time.time()
    jobs = [(args.first_seed + k, args.years) for k in range(args.seeds)]
    if args.workers > 1:
        with ProcessPoolExecutor(args.workers) as pool:
            runs = list(pool.map(one_market, jobs))
    else:
        runs = [one_market(job) for job in jobs]
    print(f"{args.seeds} markets of {args.years} years each, simulated in {time.time() - began:.0f} s\n")
    print(f"{'':46s} {'simulated':>9s} {'(most markets)':>17s} {'real':>8s}")
    misses = 0
    for key, label, tolerance, style in ROWS:
        values = np.array([run[key] for run in runs])
        middle = np.mean(values) if key in AVERAGED else np.median(values)
        low, high = np.percentile(values, 10), np.percentile(values, 90)
        real = reference.get(key)
        verdict = ""
        if real is not None and tolerance is not None:
            off = abs(middle - real) > tolerance * abs(real)
            verdict = "  <-- off" if off else ""
            misses += off
        real_text = show(real, style) if real is not None else "       "
        print(f"{label:46s} {show(middle, style):>9s} {show(low, style):>8s} to{show(high, style):>7s} {real_text:>8s}{verdict}")
    if reference:
        print(f"\nReal figures: {reference.get('source', '')}")
        print(f"{misses} of the compared figures are further from the real one than the allowed margin.")
    else:
        print("\nNo real figures yet: run tools/calibrate.py to measure them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
