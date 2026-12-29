"""The companies that trade in the simulated market."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Company:
    ticker: str
    name: str
    sector: str
    price: float            # share price on the first day
    shares: float           # shares outstanding; price x shares = company value
    beta: float             # how strongly it moves with the whole market
    idio_vol: float         # company-specific volatility, per year
    avg_volume: float       # typical number of shares traded per day
    growth: float = 0.0     # long-run yearly return beyond what beta explains
    spread_bps: float = 2.0  # typical bid/ask spread, in hundredths of a percent
    sector_beta: float = 1.0  # how strongly it moves with its sector
    pe: float = 20.0        # its usual price/earnings ratio (share price / yearly profit per share)
    report_lag: int = 20    # trading days into each calendar quarter that it reports earnings
    payout: float = 0.0     # share of its profit handed to shareholders as dividends (0 = none)
    about: str = ""         # one line on what the company does


def default_companies() -> list[Company]:
    """The built-in fictional companies (see tools/calibrate.py)."""
    from .presets import COMPANIES

    return [Company(**row) for row in COMPANIES]
