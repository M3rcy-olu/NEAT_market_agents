"""The market simulator.

How time works
--------------
The market advances one minute at a time.  A trading day has 390 minutes
(09:30 to 16:00) and a model year has 252 trading days.  At the start of each
day the engine works out that whole day's prices in one go, keeps them
private, and then reveals them a minute at a time as `step()` is called.
Nothing outside this module can see a price before its minute has passed.

How prices move
---------------
Each stock's return in a minute is the sum of four parts:

    drift  +  beta * market shock  +  sector shock  +  company shock

All stocks share the market shock, stocks in one sector share the sector
shock, and the company shock is private.  That is what makes stocks move
together partly, the way real ones do.  Returns are added to the *logarithm*
of the price, so a price can fall towards zero but never below it.

The market is always in one of three regimes (bull, sideways, bear) that set
the market's drift and volatility.  The regime can change on any day.

Calm and storm
--------------
On top of the regime, the size of the shocks changes from day to day.  The
market has a "storminess" that drifts slowly, rises after falls, and scales
the market shock; every company has one of its own.  This gives the calm
stretches, turbulent stretches and occasional extreme days of a real market.

News and earnings
-----------------
Some moves arrive as sudden jumps with a headline: surprise news about a
company, a sector or the whole market; scheduled economic announcements; and
each company's quarterly earnings report.  Most of a jump lands at once and
the rest follows over the next minutes (news) or weeks (earnings).

Each company has profits that grow, surprise and disappoint.  They set a
fair value, and the share price is pulled gently towards it.

Everything random comes from one seeded generator, so the same seed always
produces the same market, however it is stepped.
"""

from __future__ import annotations

import calendar
import datetime as _dt
import math
from dataclasses import dataclass, field
from typing import Callable, NamedTuple, Optional, Sequence

import numpy as np

from . import headlines
from .companies import Company, default_companies

# Raise this whenever a change means the same seed gives a different market,
# so that saved games from the old market are not replayed on the new one.
ENGINE_VERSION = 3

TRADING_DAYS = 252  # trading days in a model year
MINUTES = 390       # minutes in one session, 09:30 to 16:00
_OPEN_SECONDS = 9 * 3600 + 30 * 60
_INTRADAY = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60}
_QUARTER_DAYS = 365.25 * 5 / 7 / 4      # weekdays in a calendar quarter
# A surprise is never tiny: its size is a floor plus a long-tailed extra,
# scaled so that sizes have a spread of 1.  `_JUMP_MEAN` is the average size.
_JUMP_FLOOR, _JUMP_TAIL = 0.4, 0.4783
_JUMP_MEAN = _JUMP_FLOOR + _JUMP_TAIL
_RATE_MINUTE = 270                      # rate decisions are announced at 14:00
_RATE_MONTHS = (1, 3, 5, 6, 7, 9, 11, 12)
_FRIGHT_FADE = 0.5                      # share of a jolt to storminess left a day later


@dataclass(frozen=True)
class Regime:
    """A market mood.  Rates are per year."""

    name: str
    drift: float       # expected return of the whole market
    vol: float         # volatility of the whole market
    mean_days: float   # how long it lasts on average, in trading days.  It ends
                       # in two stages, so very short and very long spells are rare.
    next: tuple        # ((regime name, probability), ...) for when it ends
    idio_scale: float = 1.0    # multiplies sector and company volatility
    volume_scale: float = 1.0  # multiplies trading volume
    spread_scale: float = 1.0  # multiplies bid/ask spreads
    profit_tilt: float = 0.0   # yearly lift (+) or drag (-) on company profits


DEFAULT_REGIMES = (
    Regime("bull", 0.20, 0.135, 500, (("sideways", 0.7), ("bear", 0.3)),
           idio_scale=0.95, volume_scale=0.95, spread_scale=1.0, profit_tilt=0.02),
    Regime("sideways", 0.02, 0.18, 120, (("bull", 0.6), ("bear", 0.4)),
           idio_scale=1.0, volume_scale=1.0, spread_scale=1.2, profit_tilt=-0.02),
    Regime("bear", -0.25, 0.29, 150, (("bull", 0.5), ("sideways", 0.5)),
           idio_scale=1.25, volume_scale=1.35, spread_scale=2.0, profit_tilt=-0.10),
)


def regime_shares(regimes: Sequence[Regime] = DEFAULT_REGIMES) -> np.ndarray:
    """Long-run fraction of time spent in each regime."""
    regimes = list(regimes)
    index = {r.name: i for i, r in enumerate(regimes)}
    p = np.zeros((len(regimes), len(regimes)))
    for i, r in enumerate(regimes):
        leave = 1.0 / r.mean_days
        p[i, i] = 1.0 - leave
        total = sum(w for _, w in r.next)
        for name, w in r.next:
            p[i, index[name]] += leave * w / total
    shares = np.linalg.matrix_power(p, 1 << 20)[0]
    return shares / shares.sum()


def long_run_market_vol(regimes: Sequence[Regime] = DEFAULT_REGIMES) -> float:
    """The market shock's volatility per year, averaged over all regimes."""
    shares = regime_shares(regimes)
    return math.sqrt(sum(w * r.vol ** 2 for w, r in zip(shares, regimes)))


@dataclass
class MarketConfig:
    """Settings for the whole market.  Rates are per year."""

    risk_free: float = 0.03          # return on cash; stocks are priced above it
    sector_vol: float = 0.07         # volatility of each sector's shared shock
    overnight_share: float = 0.20    # share of a day's variance that arrives as the opening gap
    alpha_reversion: float = 0.5     # how fast a company's growth edge drifts back to normal
    alpha_vol: float = 0.05          # how much that growth edge wanders

    # Calm and storm.  A "swing" is how far the size of the shocks strays from
    # normal (0 switches it off, 0.4 means it is often 40% larger or smaller).
    vol_memory: float = 0.97         # share of the market's storminess that carries to the next day
    vol_swing: float = 0.50          # how far the market's storminess strays
    vol_jitter: float = 0.28         # extra swing that lasts a single day
    vol_fear: float = 0.6            # how strongly a falling market stirs up storminess (0 to 1)
    vol_fright: float = 0.10         # the jolt a sharp fall gives the next few days
    vol_spillover: float = 0.25      # share of the market's storminess that reaches company shocks
    company_vol_memory: float = 0.94
    company_vol_swing: float = 0.50
    company_vol_jitter: float = 0.30

    # Surprise news.  Company and market news are sized in "ordinary days":
    # 2.0 means a typical item moves the price as much as two normal days.
    news_per_year: float = 6.0       # items per company
    news_impact: float = 2.2
    sector_news_per_year: float = 2.0  # items per sector
    sector_news_impact: float = 0.015  # typical move of the sector (1.5%)
    market_news_per_year: float = 5.0
    market_news_impact: float = 1.2
    market_news_downside: float = 1.6  # how much harder bad market news lands than good
    news_overnight_prob: float = 0.5  # chance a news item lands outside trading hours
    news_echo: float = 0.2           # share of a news move that follows over the next minutes

    # Scheduled economic announcements, also sized in ordinary market days.
    macro_events: bool = True
    rate_decision_impact: float = 0.8
    data_release_impact: float = 0.5

    # Quarterly earnings.
    earnings: bool = True
    earnings_impact: float = 3.5     # typical move on the report, in ordinary company days
    earnings_surprise: float = 4.0   # typical gap between profit and forecast, same units
    earnings_drift: float = 0.2      # share of the move that follows over the next weeks
    earnings_drift_days: float = 15.0
    value_pull: float = 0.30         # how fast the price is pulled to fair value, per year
    value_follow: float = 0.30       # how fast profits catch up with the price, per year

    # Dividends: the share of its profit a company hands to its shareholders.
    # Each one is declared with an earnings report and paid a set number of
    # trading days later, before the open, to whoever held the shares at the
    # close the day before.  The share price opens lower by the same amount.
    dividends: bool = True
    dividend_lag: int = 10           # trading days from the report to the payment

    intraday_keep_days: int = 30     # days of minute-by-minute history to keep
    start_date: str = "2024-01-01"   # calendar date of trading day 0
    index_symbol: str = "SMX"
    index_base: float = 1000.0
    regimes: Sequence[Regime] = DEFAULT_REGIMES


@dataclass(frozen=True)
class Event:
    """Something that moved prices.  `minute` is -1 for news that arrived
    before the open, otherwise the minute of the session it hit.

    `kind` is one of: "news" (one company), "earnings" (one company),
    "sector_news", "market_news", "rates", "jobs", "inflation", and
    "dividend" (one company paying its shareholders; not news, but the share
    price opens lower by what was paid).
    """

    day: int
    minute: int
    symbol: Optional[str]   # None for news about a sector or the whole market
    kind: str
    impact: float           # the size of the move it caused, as a log return
    time: int               # epoch seconds
    headline: str = ""
    sector: Optional[str] = None    # set for sector news
    strength: float = 0.0   # the move measured in ordinary days' worth of movement
    detail: Optional[dict] = None   # the figures behind the headline, if any


@dataclass(frozen=True)
class EarningsReport:
    """One quarterly report."""

    ticker: str
    day: int
    time: int               # epoch seconds
    quarter: str            # the quarter reported on, e.g. "Q4 2024"
    eps: float              # profit per share for the quarter
    estimate: float         # what analysts expected
    surprise: float         # how far profit beat (+) or missed (-) that, as a fraction
    outlook: int            # +1 the company raised its forecast, -1 cut it, 0 kept it
    move: float             # the jump it caused at the open, as a log return
    dividend: float = 0.0   # the dividend per share it declared for the quarter (0 = none)


class Fundamentals(NamedTuple):
    """What is publicly known about a company's profits."""

    eps: float                        # profit per share over the last four quarters
    pe: Optional[float]               # share price divided by that profit
    eps_growth: Optional[float]       # change in that profit from a year earlier
    next_report: int                  # trading day of the next earnings report
    next_report_time: int             # the same moment in epoch seconds
    last_report: Optional[EarningsReport]
    dividend: float = 0.0             # dividends per share over a year, at the current rate
    dividend_yield: float = 0.0       # that as a fraction of the share price
    next_dividend: Optional[int] = None       # trading day the next one is paid (None: pays none)
    next_dividend_time: Optional[int] = None  # the same morning in epoch seconds


class Scheduled(NamedTuple):
    """Something on the calendar.  Only the date is known in advance."""

    day: int
    minute: int             # -1 for before the open
    time: int               # epoch seconds
    kind: str               # "earnings", "dividend", "rates", "jobs" or "inflation"
    symbol: Optional[str]
    title: str
    amount: Optional[float] = None   # dividends: dollars per share, once it has been declared


class Bar(NamedTuple):
    open: float
    high: float
    low: float
    close: float
    volume: float


class Quote(NamedTuple):
    bid: float
    ask: float
    last: float


@dataclass
class Bars:
    """A run of price bars, oldest first, as parallel numpy arrays.
    `time` is the start of each bar in epoch seconds."""

    symbol: str
    timeframe: str
    time: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    volume: np.ndarray

    def __len__(self) -> int:
        return len(self.time)

    def df(self):
        """The bars as a pandas DataFrame (needs pandas installed)."""
        import pandas as pd

        return pd.DataFrame(
            {"open": self.open, "high": self.high, "low": self.low,
             "close": self.close, "volume": self.volume},
            index=pd.to_datetime(self.time, unit="s"),
        )

    def to_dicts(self) -> list:
        return [
            {"time": int(t), "open": float(o), "high": float(h),
             "low": float(l), "close": float(c), "volume": float(v)}
            for t, o, h, l, c, v in zip(self.time, self.open, self.high,
                                        self.low, self.close, self.volume)
        ]


@dataclass
class _DayData:
    """One day's minute bars for every symbol; arrays are (390, symbols)."""

    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    volume: np.ndarray
    regime: str
    events: list = field(default_factory=list)
    dividends: dict = field(default_factory=dict)   # ticker -> paid per share this morning


class _DailyStore:
    """Daily bars for every symbol in arrays that grow as days are added."""

    FIELDS = ("open", "high", "low", "close", "volume")

    def __init__(self, columns: int, capacity: int = 512):
        self.n = 0
        for name in self.FIELDS:
            setattr(self, name, np.empty((capacity, columns)))

    def append(self, **values) -> None:
        if self.n == len(self.open):
            for name in self.FIELDS:
                old = getattr(self, name)
                new = np.empty((2 * len(old), old.shape[1]))
                new[: self.n] = old[: self.n]
                setattr(self, name, new)
        for name in self.FIELDS:
            getattr(self, name)[self.n] = values[name]
        self.n += 1


def _aggregate(group, time, o, h, l, c, v):
    """Merge consecutive bars that share a group id into one bar each."""
    if len(group) == 0:
        return time, o, h, l, c, v
    starts = np.flatnonzero(np.diff(group, prepend=group[0] - 1))
    ends = np.append(starts[1:], len(group)) - 1
    return (time[starts], o[starts], np.maximum.reduceat(h, starts),
            np.minimum.reduceat(l, starts), c[ends], np.add.reduceat(v, starts))


class Market:
    """A simulated stock market.

        market = Market(seed=7)        # starts with a year of history
        market.step()                  # one minute passes
        market.step_day()              # run to the close
        market.price("ORBX")
        market.bars("ORBX", "1d", count=50)

    `warmup_days` trading days are simulated up front so charts and
    indicators have history to work with.
    """

    def __init__(self, companies: Optional[Sequence[Company]] = None,
                 seed: Optional[int] = None,
                 config: Optional[MarketConfig] = None,
                 warmup_days: int = TRADING_DAYS,
                 initial_regime: Optional[str] = None):
        self.config = cfg = config or MarketConfig()
        self.seed = seed
        self._rng = np.random.default_rng(seed)

        companies = list(companies) if companies is not None else default_companies()
        if not companies:
            raise ValueError("the market needs at least one company")
        self.companies = {c.ticker: c for c in companies}
        if len(self.companies) != len(companies):
            raise ValueError("company tickers must be unique")
        if cfg.index_symbol in self.companies:
            raise ValueError(f"{cfg.index_symbol!r} is reserved for the index")
        self.tickers = [c.ticker for c in companies]
        self._company_list = companies
        self.index_symbol = cfg.index_symbol
        self.symbols = self.tickers + [self.index_symbol]
        self._col = {s: i for i, s in enumerate(self.symbols)}
        self.n = n = len(companies)

        sectors = sorted({c.sector for c in companies})
        self.sectors = sectors
        self._sector_of = np.array([sectors.index(c.sector) for c in companies])
        self._beta = np.array([c.beta for c in companies], dtype=float)
        self._sector_beta = np.array([c.sector_beta for c in companies], dtype=float)
        self._idio = np.array([c.idio_vol for c in companies], dtype=float)
        self._avg_volume = np.array([c.avg_volume for c in companies], dtype=float)
        self._shares = np.array([c.shares for c in companies], dtype=float)
        self._alpha_base = np.array([c.growth for c in companies], dtype=float)
        self._spread_bps = np.array([c.spread_bps for c in companies], dtype=float)
        price0 = np.array([c.price for c in companies], dtype=float)
        if np.any(price0 <= 0):
            raise ValueError("starting prices must be positive")

        # --- how a day's variance and volume are spread over the session ---
        # Slot 0 is the overnight gap; slots 1..390 are the session's minutes.
        # Both volatility and volume are highest near the open and the close.
        m = np.arange(MINUTES)
        var_shape = 1.0 + 2.0 * np.exp(-m / 20.0) + 0.8 * np.exp(-(MINUTES - 1 - m) / 25.0)
        self._slot_var = np.concatenate((
            [cfg.overnight_share],
            (1.0 - cfg.overnight_share) * var_shape / var_shape.sum(),
        ))
        vol_shape = 1.0 + 3.0 * np.exp(-m / 15.0) + 2.5 * np.exp(-(MINUTES - 1 - m) / 12.0)
        self._volume_profile = vol_shape / vol_shape.sum()

        # --- regimes ---
        self._regimes = {r.name: r for r in cfg.regimes}
        for r in cfg.regimes:
            for name, _ in r.next:
                if name not in self._regimes:
                    raise ValueError(f"regime {r.name!r} leads to unknown regime {name!r}")
        shares = regime_shares(cfg.regimes)
        if initial_regime is None:
            names = [r.name for r in cfg.regimes]
            initial_regime = names[self._rng.choice(len(names), p=shares)]
        self._regime = self._regimes[initial_regime]
        self._regime_stage = int(self._rng.integers(0, 2))

        # --- calendar: weekdays only, starting on config.start_date ---
        start = _dt.date.fromisoformat(cfg.start_date)
        while start.weekday() > 4:
            start += _dt.timedelta(days=1)
        monday = start - _dt.timedelta(days=start.weekday())
        self._monday = monday
        self._epoch0 = calendar.timegm(monday.timetuple())
        self._start_offset = start.weekday()

        # --- calm and storm ---
        # Storminess is kept as the logarithm of a multiplier on the shocks:
        # 0 is a normal day.  It starts wherever a long-running market might be.
        self._storm = float(cfg.vol_swing * self._rng.standard_normal())
        self._fright = 0.0                        # the short-lived jolt after a sharp move
        self._company_storm = cfg.company_vol_swing * self._rng.standard_normal(n)
        # How much the market's storminess varies in all (slow part, jolt,
        # single-day part), needed to keep the yearly volatility unchanged.
        stir = cfg.vol_swing * math.sqrt(1.0 - cfg.vol_memory ** 2) * cfg.vol_fear
        self._storm_spread = (cfg.vol_swing ** 2 + cfg.vol_jitter ** 2
                              + cfg.vol_fright ** 2 / (1.0 - _FRIGHT_FADE ** 2)
                              + 2.0 * stir * cfg.vol_fright / (1.0 - _FRIGHT_FADE * cfg.vol_memory))

        # --- jumps ---
        # Each kind of volatility is a yearly budget.  Whatever part of it
        # arrives as jumps (news, announcements, earnings) is taken out of the
        # ordinary minute-to-minute movement, so the total stays as calibrated.
        def ordinary(jump_share: float) -> float:
            return math.sqrt(max(0.3, 1.0 - jump_share))

        reports_per_year = TRADING_DAYS / _QUARTER_DAYS
        company_days = cfg.news_per_year * cfg.news_impact ** 2
        if cfg.earnings:
            company_days += reports_per_year * cfg.earnings_impact ** 2
        self._company_ordinary = ordinary(company_days / TRADING_DAYS)
        # Bad market news lands harder than good.  The two sizes are set so the
        # typical item is unchanged, and the small downward lean this gives the
        # market is handed back as drift (`_news_lean`, in ordinary days a year).
        lopsided = max(cfg.market_news_downside, 1e-9)
        self._news_up, self._news_down = 2.0 / (1.0 + lopsided), 2.0 * lopsided / (1.0 + lopsided)
        self._news_lean = (cfg.market_news_per_year * cfg.market_news_impact * _JUMP_MEAN
                           * 0.5 * (self._news_down - self._news_up))
        market_days = (cfg.market_news_per_year * cfg.market_news_impact ** 2
                       * 0.5 * (self._news_up ** 2 + self._news_down ** 2))
        if cfg.macro_events:
            market_days += (len(_RATE_MONTHS) * cfg.rate_decision_impact ** 2
                            + 24 * cfg.data_release_impact ** 2)
        self._market_ordinary = ordinary(market_days / TRADING_DAYS)
        self._sector_ordinary = ordinary(
            cfg.sector_news_per_year * cfg.sector_news_impact ** 2 / cfg.sector_vol ** 2
            if cfg.sector_vol > 0 else 0.0)
        tail = np.exp(-np.arange(90) / 25.0)      # how the rest of a news move arrives
        self._echo_tail = tail / tail.sum()
        self._echo_fast = np.zeros(n)             # news moves still to come, per company
        self._echo_slow = np.zeros(n)             # earnings moves still to come
        self._policy_rate = round(cfg.risk_free * 400.0) / 4.0   # percent, in quarter points
        self._rate_announced = self._policy_rate  # the same, as far as traders have been told
        self._inflation = 2.6                     # percent per year

        # --- profits ---
        # Profit per share starts where the company's usual price/earnings
        # ratio puts it, and grows at the pace its share price is set to grow
        # in the long run, so neither can run away from the other.
        self._fair_pe = np.array([c.pe for c in companies], dtype=float)
        self._report_lag = [int(c.report_lag) for c in companies]
        if np.any(self._fair_pe <= 0) or min(self._report_lag) < 0 or max(self._report_lag) > 55:
            raise ValueError("pe must be positive and report_lag between 0 and 55")
        self._eps_level = price0 / self._fair_pe / 4.0     # expected profit for the coming quarter
        mean_drift = float(sum(w * r.drift for w, r in zip(shares, cfg.regimes)))
        mean_var = sum(w * ((self._beta * r.vol) ** 2
                            + (self._sector_beta * cfg.sector_vol * r.idio_scale) ** 2
                            + (self._idio * r.idio_scale) ** 2)
                       for w, r in zip(shares, cfg.regimes))
        # Dividends.  What a company pays out is profit it does not put back
        # into growing, so a company that pays grows that much slower.
        payout = np.array([c.payout for c in companies], dtype=float)
        if np.any(payout < 0) or np.any(payout > 0.9):
            raise ValueError("payout must be between 0 and 0.9")
        if not 0 <= int(cfg.dividend_lag) <= 30:
            raise ValueError("dividend_lag must be between 0 and 30 trading days")
        self._payout = payout if (cfg.dividends and cfg.earnings) else np.zeros(n)
        self._eps_growth = np.maximum(0.02, cfg.risk_free + self._beta * (mean_drift - cfg.risk_free)
                                      + self._alpha_base - 0.5 * mean_var) - self._payout / self._fair_pe
        quarter_growth = self._eps_growth * _QUARTER_DAYS / TRADING_DAYS
        # Two years of made-up past quarters, so yearly figures exist from day 0.
        self._eps_quarters = [
            [round(float(self._eps_level[i] * math.exp(-quarter_growth[i] * k)), 2)
             for k in range(8, 0, -1)] for i in range(n)]
        self._reports: list = [[] for _ in range(n)]
        # The dividend per share each company pays a quarter, in whole cents.
        self._dividend = np.array([round(self._payout[i] * sum(self._eps_quarters[i][-4:]) / 4.0, 2)
                                   for i in range(n)])

        # --- state ---
        self._logp = np.log(price0)          # unrounded log price at the last close
        self._alpha = self._alpha_base.copy()
        self._index_level = float(cfg.index_base)   # unrounded index at the last close
        self._initial = np.append(np.round(price0, 2), round(cfg.index_base, 2))
        self._daily = _DailyStore(n + 1)
        self._intraday: dict = {}            # day -> _DayData, most recent days only
        self._plan: Optional[_DayData] = None
        self._pending: list = []             # today's events not yet revealed
        self._pending_i = 0
        self._listeners: list = []
        self.regime_history: list = []       # regime name for each completed day
        self.events: list = []               # every event revealed so far

        # day -1 "finished" means the first step() opens day 0.
        self.day = -1
        self.minute = MINUTES

        if warmup_days > 0:
            self.step_day(warmup_days)

    # ------------------------------------------------------------------ clock

    @property
    def day_complete(self) -> bool:
        """True between the close of one session and the open of the next."""
        return self.minute >= MINUTES

    @property
    def tick(self) -> int:
        """Minutes of trading revealed since day 0; only ever goes up."""
        return self.day * MINUTES + self.minute

    @property
    def time(self) -> int:
        """The current moment in epoch seconds."""
        return int(self._day_epoch(max(self.day, 0))) + _OPEN_SECONDS + 60 * (
            self.minute if self.day >= 0 else 0)

    @property
    def date(self) -> _dt.date:
        return _dt.datetime.fromtimestamp(
            int(self._day_epoch(max(self.day, 0))), _dt.timezone.utc).date()

    @property
    def regime(self) -> str:
        """The market's current mood.  Real traders have to guess this."""
        return self._regime.name

    def step(self, minutes: int = 1) -> None:
        """Let `minutes` minutes of trading pass."""
        remaining = int(minutes)
        while remaining > 0:
            if self.minute >= MINUTES:
                self._start_day()
            chunk = 1
            # When nobody is waiting on individual minutes (no order about to
            # fill, no minute-by-minute strategy), reveal the rest in one go,
            # or as far as the first minute somebody is watching for.
            if remaining > 1 and not self._anyone_busy():
                chunk = self._quiet_minutes(min(remaining, MINUTES - self.minute))
            self._reveal(chunk)
            remaining -= chunk

    def step_day(self, days: int = 1) -> None:
        """Run to the close.  If the market is already closed, run the whole
        next day.  With `days` > 1, keep going for that many closes."""
        for _ in range(int(days)):
            if self.minute >= MINUTES:
                self.step(1)
            self.step(MINUTES - self.minute)

    def subscribe(self, callback: Callable[["Market"], None],
                  busy: Optional[Callable[[], bool]] = None,
                  watch: Optional[Callable[[], list]] = None) -> Callable[[], None]:
        """Call `callback(market)` whenever time has moved.

        `busy` says whether the listener needs to see every single minute
        right now.  Leave it out and the listener is called every minute.
        A listener that is not busy is still called at the end of each
        `step()` and at every close.

        `watch` is for a listener that is only waiting for prices to reach
        certain levels.  It returns a list of (symbol, at_or_below,
        at_or_above), where either level may be None, and the listener is
        called after the first minute in which a price touches one of them.

        Returns a function that unsubscribes.
        """
        entry = (callback, busy, watch)
        self._listeners.append(entry)

        def unsubscribe() -> None:
            if entry in self._listeners:
                self._listeners.remove(entry)

        return unsubscribe

    def _anyone_busy(self) -> bool:
        return any(busy is None or busy() for _, busy, _ in self._listeners)

    def _quiet_minutes(self, most: int) -> int:
        """How many of the next `most` minutes can pass in one go: up to and
        including the first one that touches a price a listener is watching."""
        plan, start = self._plan, self.minute
        for _, _, watch in self._listeners:
            if watch is None or most <= 1:
                continue
            for symbol, below, above in watch():
                i = self._column(symbol)
                if below is not None:
                    hit = np.flatnonzero(plan.low[start:start + most, i] <= below)
                    if len(hit):
                        most = int(hit[0]) + 1
                if above is not None:
                    hit = np.flatnonzero(plan.high[start:start + most, i] >= above)
                    if len(hit):
                        most = int(hit[0]) + 1
        return max(most, 1)

    def _start_day(self) -> None:
        self.day += 1
        self.minute = 0
        self._plan = self._generate_day()
        self._pending = sorted(self._plan.events, key=lambda e: e.minute)
        self._pending_i = 0
        self._intraday[self.day] = self._plan
        while len(self._intraday) > max(1, self.config.intraday_keep_days):
            del self._intraday[next(iter(self._intraday))]

    def _reveal(self, minutes: int) -> None:
        self.minute += minutes
        while (self._pending_i < len(self._pending)
               and self._pending[self._pending_i].minute < self.minute):
            event = self._pending[self._pending_i]
            self.events.append(event)
            if event.kind == "rates" and event.detail:
                self._rate_announced = float(event.detail["rate"])
            self._pending_i += 1
        if self.minute >= MINUTES:
            p = self._plan
            self._daily.append(open=p.open[0], high=p.high.max(axis=0),
                               low=p.low.min(axis=0), close=p.close[-1],
                               volume=p.volume.sum(axis=0))
            self.regime_history.append(p.regime)
        for callback, _, _ in tuple(self._listeners):
            callback(self)

    # ------------------------------------------------------- price generation

    def _generate_day(self) -> _DayData:
        cfg, rng, n = self.config, self._rng, self.n
        dt = 1.0 / TRADING_DAYS
        slots = MINUTES + 1
        day = self.day

        # 1. The regime may change on any day.
        if day > 0 and rng.random() < 2.0 / self._regime.mean_days:
            self._regime_stage += 1
            if self._regime_stage >= 2:
                names = [name for name, _ in self._regime.next]
                weights = np.array([w for _, w in self._regime.next], dtype=float)
                self._regime = self._regimes[names[rng.choice(len(names), p=weights / weights.sum())]]
                self._regime_stage = 0
        reg = self._regime

        # 2. Each company's growth edge wanders slowly around its normal level.
        self._alpha += (cfg.alpha_reversion * (self._alpha_base - self._alpha) * dt
                        + cfg.alpha_vol * math.sqrt(dt) * rng.standard_normal(n))

        # 3. How stormy today is.  Each multiplier averages 1 once squared, so
        #    storms make volatility uneven without changing its yearly total.
        market_storm = math.exp(self._storm + self._fright
                                + cfg.vol_jitter * rng.standard_normal() - self._storm_spread)
        spill = cfg.vol_spillover * self._storm - (cfg.vol_spillover * cfg.vol_swing) ** 2
        sector_storm = math.exp(spill)
        company_storm = np.exp(self._company_storm + spill
                               + cfg.company_vol_jitter * rng.standard_normal(n)
                               - cfg.company_vol_swing ** 2 - cfg.company_vol_jitter ** 2)

        # 4. Volatility per year: what is usual in this regime, and today's
        #    ordinary (jump-free) part of it.
        usual_var = ((self._beta * reg.vol) ** 2
                     + (self._sector_beta * cfg.sector_vol * reg.idio_scale) ** 2
                     + (self._idio * reg.idio_scale) ** 2)
        market_vol = reg.vol * self._market_ordinary * market_storm
        sector_vol = cfg.sector_vol * reg.idio_scale * self._sector_ordinary * sector_storm
        idio_vol = self._idio * reg.idio_scale * self._company_ordinary * company_storm
        today_var = ((self._beta * market_vol) ** 2 + (self._sector_beta * sector_vol) ** 2
                     + idio_vol ** 2)

        # 5. Drift: the reward for risk, the company's own edge, a gentle pull
        #    towards fair value, and what is still to come from earlier news.
        mu = (cfg.risk_free + self._beta * (reg.drift - cfg.risk_free) + self._alpha
              + self._beta * self._news_lean * reg.vol * math.sqrt(dt))
        if cfg.earnings and cfg.value_pull:
            mu = mu + cfg.value_pull * np.clip(self._fair_log() - self._logp, -2.0, 2.0)
        fast = 0.5 * self._echo_fast
        slow = self._echo_slow / max(cfg.earnings_drift_days, 1.0)
        self._echo_fast -= fast
        self._echo_slow -= slow

        # 6. Random shocks for every slot: one for the market, one per sector,
        #    one per company.
        var_share = self._slot_var                 # (slots,)
        sd = np.sqrt(var_share * dt)               # (slots,)
        z_market = rng.standard_normal(slots)
        z_sector = rng.standard_normal((slots, len(self.sectors)))
        z_company = rng.standard_normal((slots, n))
        market_part = market_vol * sd * z_market   # the market shock, per slot

        r = ((((mu - 0.5 * today_var) * dt + fast + slow)[None, :]) * var_share[:, None]
             + self._beta[None, :] * market_part[:, None]
             + self._sector_beta[None, :] * (sector_vol * sd[:, None] * z_sector)[:, self._sector_of]
             + idio_vol[None, :] * sd[:, None] * z_company)   # (slots, n) log returns

        # 7. Jumps: news, announcements and earnings.
        events = []
        lifts = []      # (slot, size of the move per company), for the volume model
        paid = np.zeros(n)      # dividends paid this morning, dollars per share
        drop = np.zeros(n)      # what that takes off each share price, as a log return
        day_epoch = int(self._day_epoch(day))
        company_day = self._idio * reg.idio_scale * math.sqrt(dt)   # an ordinary company-specific day
        market_day = reg.vol * math.sqrt(dt)                        # an ordinary day for the market
        echo_tail = self._echo_tail
        market_jump = 0.0

        def surprise() -> float:
            """How big a piece of news is, and which way it cuts."""
            size = _JUMP_FLOOR + float(rng.exponential(_JUMP_TAIL))
            return size if rng.random() < 0.5 else -size

        def news_slot() -> int:
            if rng.random() < cfg.news_overnight_prob:
                return 0
            return int(rng.integers(1, slots))

        def stamp(slot: int) -> int:
            return day_epoch + _OPEN_SECONDS + 60 * max(slot - 1, 0)

        def strike(slot: int, move: np.ndarray) -> None:
            """A sudden move (one value per company): most of it lands in
            `slot`, the rest over the minutes that follow."""
            later = move * cfg.news_echo
            r[slot] += move - later
            room = min(len(echo_tail), slots - 1 - slot)
            if room > 0:
                r[slot + 1: slot + 1 + room] += echo_tail[:room, None] * later[None, :]
            self._echo_fast += later * echo_tail[room:].sum()   # past the close: for the next days
            lifts.append((slot, np.abs(move)))

        def one_company(i: int, size: float) -> np.ndarray:
            move = np.zeros(n)
            move[i] = size
            return move

        # ... surprise news about one company
        counts = rng.poisson(cfg.news_per_year * dt, n)
        for i in np.flatnonzero(counts):
            company = self._company_list[i]
            for _ in range(int(counts[i])):
                strength = cfg.news_impact * surprise()
                slot, variant = news_slot(), int(rng.integers(0, 1 << 30))
                impact = strength * float(company_day[i])
                strike(slot, one_company(i, impact))
                events.append(Event(
                    day, slot - 1, company.ticker, "news", impact, stamp(slot),
                    headlines.company_news(company.ticker, company.name, company.sector,
                                           strength, variant),
                    strength=strength))

        # ... about one sector
        counts = rng.poisson(cfg.sector_news_per_year * dt, len(self.sectors))
        for k in np.flatnonzero(counts):
            for _ in range(int(counts[k])):
                impact = cfg.sector_news_impact * surprise()
                slot, variant = news_slot(), int(rng.integers(0, 1 << 30))
                strike(slot, np.where(self._sector_of == k, self._sector_beta * impact, 0.0))
                strength = impact / market_day
                events.append(Event(
                    day, slot - 1, None, "sector_news", impact, stamp(slot),
                    headlines.sector_news(self.sectors[k], strength, variant),
                    sector=self.sectors[k], strength=strength))

        # ... about the whole market
        def market_event(kind: str, slot: int, strength: float, headline: str,
                         detail: Optional[dict] = None) -> None:
            nonlocal market_jump
            impact = strength * market_day
            market_jump += impact
            strike(slot, self._beta * impact)
            events.append(Event(day, slot - 1, None, kind, impact, stamp(slot), headline,
                                strength=strength, detail=detail))

        for _ in range(int(rng.poisson(cfg.market_news_per_year * dt))):
            strength = cfg.market_news_impact * surprise()
            strength *= self._news_up if strength > 0 else self._news_down
            slot, variant = news_slot(), int(rng.integers(0, 1 << 30))
            market_event("market_news", slot, strength, headlines.market_news(strength, variant))

        # ... scheduled announcements and earnings reports
        for minute, kind, symbol, _title in self._scheduled(day):
            if kind == "jobs":
                z = float(rng.standard_normal())
                jobs = int(round(150 + 75 * z)) * 1000
                strength = cfg.data_release_impact * z
                market_event(kind, 0, strength, headlines.jobs_report(jobs, z), {"jobs": jobs})
            elif kind == "inflation":
                z = float(rng.standard_normal())       # positive means prices rose faster
                previous = self._inflation
                self._inflation = float(np.clip(
                    previous + 0.1 * (2.5 - previous) + 0.15 * z, 0.3, 12.0))
                strength = -cfg.data_release_impact * z
                market_event(kind, 0, strength,
                             headlines.inflation_report(self._inflation, previous, -z),
                             {"inflation": round(self._inflation, 1)})
            elif kind == "rates":
                # Cuts are likelier when the market is falling, increases when it is strong.
                cut, hold, _ = ((0.45, 0.50, 0.05) if reg.drift < 0 else
                                (0.10, 0.70, 0.20) if reg.drift > 0.10 else (0.20, 0.65, 0.15))
                u, z = rng.random(), surprise()
                action = "cut" if u < cut else "hold" if u < cut + hold else "raise"
                if (action == "cut" and self._policy_rate <= 0.25) or (
                        action == "raise" and self._policy_rate >= 8.0):
                    action = "hold"
                self._policy_rate += {"cut": -0.25, "hold": 0.0, "raise": 0.25}[action]
                z += {"cut": 0.4, "hold": 0.0, "raise": -0.4}[action]
                market_event(kind, minute + 1, cfg.rate_decision_impact * z,
                             headlines.rate_decision(action, self._policy_rate, z),
                             {"rate": self._policy_rate, "action": action})
            elif kind == "earnings":
                i = self._col[symbol]
                events.append(self._report_earnings(i, reg, r, float(company_day[i]),
                                                    day, stamp(0)))
                lifts.append((0, one_company(i, abs(events[-1].impact))))
            elif kind == "dividend":
                # The company hands cash to its shareholders, and is worth
                # that much less: the price opens lower by what was paid.
                i = self._col[symbol]
                amount = float(self._dividend[i])
                last = math.exp(float(self._logp[i]))
                if 0.0 < amount < 0.2 * last:
                    paid[i] = amount
                    drop[i] = math.log(1.0 - amount / last)
                    events.append(Event(
                        day, -1, symbol, "dividend", float(drop[i]), stamp(0),
                        headlines.dividend(self._company_list[i].name, amount),
                        detail={"amount": amount}))
        r[0] += drop

        # 8. Add the returns up into a price path.  Row 0 is the open (after
        #    the overnight gap); rows 1..390 are the minute closes.
        last_close = self._logp
        logp = last_close[None, :] + np.cumsum(r, axis=0)
        self._logp = logp[-1].copy()
        a, b = logp[:-1], logp[1:]                 # each minute's open and close
        move = b - a
        shape = np.sqrt(var_share[1:])[:, None]
        today_minute_sd = np.sqrt(today_var * dt)[None, :] * shape
        usual_day_sd = np.sqrt(usual_var * dt)     # a typical one-day move
        usual_minute_sd = usual_day_sd[None, :] * shape

        def cents(x):
            return np.maximum(np.rint(x * 100.0) / 100.0, 0.01)

        value = np.exp(logp)                       # unrounded prices
        price = cents(value)
        o, c = price[:-1], price[1:]

        # Highs and lows: the furthest a random path strays on its way from
        # the minute's open to its close (the exact law for a Brownian bridge).
        stray = 2.0 * today_minute_sd * today_minute_sd * rng.standard_exponential((2, MINUTES, n))
        mid = 0.5 * (a + b)
        h = cents(np.exp(mid + 0.5 * np.sqrt(move * move + stray[0])))
        l = cents(np.exp(mid - 0.5 * np.sqrt(move * move + stray[1])))
        h = np.maximum(h, np.maximum(o, c))
        l = np.minimum(l, np.minimum(o, c))

        # 9. Volume: a typical day's volume spread over the session, heavier
        #    in minutes with big moves (so also on stormy days), on days with
        #    big opening gaps, and for the hours after a piece of news.
        activity = (1.0 + 0.6 * np.minimum(np.abs(move) / usual_minute_sd, 15.0)) / 1.479
        if var_share[0] > 0:
            gap_size = np.abs(r[0] - drop) / (usual_day_sd * math.sqrt(var_share[0]))
            gap = (1.0 + 0.25 * np.minimum(gap_size, 10.0)) / 1.2
        else:
            gap = 1.0
        day_noise = rng.lognormal(-0.045, 0.3, n)
        volume = ((self._avg_volume * reg.volume_scale * gap * day_noise)[None, :]
                  * self._volume_profile[:, None] * activity
                  * rng.lognormal(-0.125, 0.5, (MINUTES, n)))
        for slot, size in lifts:
            first = max(slot - 1, 0)
            fade = np.exp(-np.arange(MINUTES - first) / 90.0)
            lift = 1.5 * np.minimum(size / usual_day_sd, 8.0)
            volume[first:, :] *= 1.0 + fade[:, None] * lift[None, :]
        volume = np.rint(volume)

        # 10. The index: the plain average of all companies.  Each day starts
        #     with every company counting equally, so the index moves by the
        #     average of their moves and no single company can take it over.
        #     Dividends count as part of a company's return, so the index is
        #     what owning every company and keeping its dividends would give.
        growth = ((value + paid[None, :]) / np.exp(last_close)[None, :]).mean(axis=1)
        exact = self._index_level * growth
        self._index_level = float(exact[-1])
        level = np.rint(exact * 100.0) / 100.0
        io, ic = level[:-1], level[1:]

        def with_index(stocks, index):
            out = np.empty((MINUTES, n + 1))
            out[:, :n] = stocks
            out[:, n] = index
            return out

        # 11. Tomorrow's storminess.  It fades towards normal, is stirred by
        #     chance, and rises when the market has just fallen.
        shock = (float(market_part.sum()) + market_jump) / (market_day * max(market_storm, 1e-9))
        shock = min(max(shock, -4.0), 4.0)
        keep, fear = cfg.vol_memory, cfg.vol_fear
        self._storm = keep * self._storm + cfg.vol_swing * math.sqrt(1.0 - keep * keep) * (
            -fear * shock + math.sqrt(1.0 - fear * fear) * float(rng.standard_normal()))
        self._fright = _FRIGHT_FADE * self._fright - cfg.vol_fright * shock
        keep = cfg.company_vol_memory
        self._company_storm = (keep * self._company_storm + cfg.company_vol_swing
                               * math.sqrt(1.0 - keep * keep) * rng.standard_normal(n))

        return _DayData(
            open=with_index(o, io), high=with_index(h, np.maximum(io, ic)),
            low=with_index(l, np.minimum(io, ic)), close=with_index(c, ic),
            volume=with_index(volume, volume.sum(axis=1)),
            regime=reg.name, events=events,
            dividends={self.tickers[i]: float(paid[i]) for i in np.flatnonzero(paid)},
        )

    # ------------------------------------------------------ profits and dates

    def _fair_log(self) -> np.ndarray:
        """Logarithm of each company's fair value: its usual price/earnings
        ratio times the profit it is expected to make over a year."""
        return np.log(self._fair_pe * 4.0 * self._eps_level)

    def _report_earnings(self, i: int, reg: Regime, r: np.ndarray, company_day: float,
                         day: int, time: int) -> Event:
        """Company `i` reports its quarter before today's open."""
        cfg, rng = self.config, self._rng
        company = self._company_list[i]
        expected = float(self._eps_level[i])
        # The usual size of a surprise, as a fraction of the expected profit.
        typical = min(max(cfg.earnings_surprise * company_day, 1e-6), 0.5)
        z_profit = float(rng.standard_normal())
        z_outlook = float(rng.laplace(0.0, 1.0 / math.sqrt(2.0)))    # long-tailed, spread of 1
        # Analysts lean cautious, so small beats are the norm; profits also
        # run ahead of forecasts in good times and behind in bad.
        bias = 0.35 * typical
        cycle = self._beta[i] * reg.profit_tilt * _QUARTER_DAYS / TRADING_DAYS
        surprise = float(np.clip(bias + cycle + typical * z_profit, -0.6, 1.0))
        relative = min(max((surprise - bias) / typical, -4.0), 4.0)

        estimate = round(expected, 2)
        eps = round(expected * (1.0 + surprise), 2)
        reported = (eps - estimate) / abs(estimate) if estimate else surprise
        outlook = 1 if z_outlook > 0.6 else -1 if z_outlook < -0.6 else 0

        # The share price reacts to the surprise and, more, to the outlook.
        move = cfg.earnings_impact * company_day * (0.6 * relative + 0.8 * z_outlook)
        jump = move * (1.0 - cfg.earnings_drift)       # the part that lands at the open
        r[0, i] += jump
        self._echo_slow[i] += move - jump

        # Next quarter's expected profit: growth, part of the surprise (the
        # rest was a one-off), the new outlook, and some catching up with
        # where the share price has gone.
        gap = float(np.clip(self._logp[i] - self._fair_log()[i], -2.0, 2.0))
        quarter = _QUARTER_DAYS / TRADING_DAYS
        self._eps_level[i] = expected * (1.0 + 0.7 * (surprise - bias)) * math.exp(
            self._eps_growth[i] * quarter + 0.5 * typical * z_outlook
            + cfg.value_follow * quarter * gap)

        # The dividend for the quarter: a set share of the past year's profit.
        # Companies hate to cut one, so it only rises, unless profit has
        # fallen so far that the old one can no longer be afforded.
        self._eps_quarters[i].append(eps)
        before = float(self._dividend[i])
        change = 0
        if self._payout[i] > 0:
            afford = max(self._payout[i] * sum(self._eps_quarters[i][-4:]) / 4.0, 0.0)
            if afford > before or afford < 0.75 * before:
                self._dividend[i] = round(afford, 2)
                change = 1 if self._dividend[i] > before else -1 if self._dividend[i] < before else 0
        dividend = float(self._dividend[i])

        date = self._date(day)
        year, q = (date.year, (date.month - 1) // 3 - 1)
        if q < 0:
            year, q = year - 1, 3
        report = EarningsReport(company.ticker, day, time, headlines.quarter_label(year, q),
                                eps, estimate, reported, outlook, jump, dividend)
        self._reports[i].append(report)
        wide = abs(relative) >= 2.0
        return Event(day, -1, company.ticker, "earnings", jump, time,
                     headlines.earnings(company.name, reported, outlook, wide),
                     strength=move / company_day if company_day > 0 else 0.0,
                     detail={"quarter": report.quarter, "eps": eps, "estimate": estimate,
                             "surprise": reported, "outlook": outlook,
                             "dividend": dividend, "dividend_change": int(change)})

    def _date(self, day: int) -> _dt.date:
        k = int(day) + self._start_offset
        return self._monday + _dt.timedelta(days=(k // 5) * 7 + k % 5)

    def _day_on_or_after(self, date: _dt.date) -> int:
        """The first trading day on or after a calendar date."""
        weeks, weekday = divmod((date - self._monday).days, 7)
        if weekday > 4:
            weeks, weekday = weeks + 1, 0
        return weeks * 5 + weekday - self._start_offset

    def _report_day(self, i: int, year: int, quarter: int) -> int:
        """The day company `i` reports in a calendar quarter (0 to 3): a
        fixed number of trading days after the quarter starts."""
        return self._day_on_or_after(_dt.date(year, 3 * quarter + 1, 1)) + self._report_lag[i]

    def _scheduled(self, day: int) -> list:
        """What the calendar holds for one day: (minute, kind, symbol, title)."""
        cfg, out = self.config, []
        date = self._date(day)
        if cfg.macro_events:
            weekday, week = date.weekday(), (date.day - 1) // 7
            if weekday == 4 and week == 0:
                out.append((-1, "jobs", None, "Jobs report"))
            if weekday == 1 and week == 1:
                out.append((-1, "inflation", None, "Inflation report"))
            if weekday == 2 and week == 2 and date.month in _RATE_MONTHS:
                out.append((_RATE_MINUTE, "rates", None, "Interest rate decision"))
        if cfg.earnings:
            quarter = (date.month - 1) // 3
            year, last = (date.year, quarter - 1) if quarter else (date.year - 1, 3)
            label = headlines.quarter_label(year, last)
            for i, company in enumerate(self._company_list):
                if self._report_day(i, date.year, quarter) == day:
                    out.append((-1, "earnings", company.ticker,
                                f"{company.name} reports {label} results"))
            for i, company in enumerate(self._company_list):
                if self._payout[i] > 0 and self._pays_on(i, day, date):
                    out.append((-1, "dividend", company.ticker,
                                f"{company.name} pays its dividend"))
        return out

    def _pays_on(self, i: int, day: int, date: _dt.date) -> bool:
        """Whether company `i` pays a dividend on this day: a set number of
        trading days after an earnings report, which may have been late in
        the quarter before."""
        lag = int(self.config.dividend_lag)
        year, quarter = date.year, (date.month - 1) // 3
        if self._report_day(i, year, quarter) + lag == day:
            return True
        year, quarter = (year, quarter - 1) if quarter else (year - 1, 3)
        return self._report_day(i, year, quarter) + lag == day

    def calendar(self, days: int = 30) -> list:
        """What is scheduled from now until `days` trading days ahead:
        earnings reports and economic announcements, soonest first.  Only
        the dates are known in advance, never the outcomes."""
        out = []
        first = max(self.day, 0)
        lag = int(self.config.dividend_lag)
        for day in range(first, first + int(days) + 1):
            epoch = int(self._day_epoch(day))
            for minute, kind, symbol, title in self._scheduled(day):
                if day == self.day and minute < self.minute:
                    continue                      # already announced
                amount = None
                if kind == "dividend" and day - lag <= self.day:
                    # The report that set it is out, so the amount is known.
                    amount = float(self._dividend[self._col[symbol]])
                    if amount <= 0:
                        continue                  # it has stopped paying one
                out.append(Scheduled(day, minute, epoch + _OPEN_SECONDS + 60 * max(minute, 0),
                                     kind, symbol, title, amount))
        out.sort(key=lambda item: (item.day, item.minute))
        return out

    def date_of(self, day: int) -> _dt.date:
        """The calendar date of a trading day, as numbered in the calendar,
        in earnings reports and in events."""
        return self._date(day)

    def next_report(self, ticker: str) -> int:
        """The trading day of a company's next earnings report."""
        i = self._column(ticker)
        if i >= self.n:
            raise KeyError(f"{ticker!r} is not a company")
        date = self._date(max(self.day, 0))
        year, quarter = date.year, (date.month - 1) // 3
        while True:
            day = self._report_day(i, year, quarter)
            if day > self.day:
                return day
            year, quarter = (year, quarter + 1) if quarter < 3 else (year + 1, 0)

    def next_dividend(self, ticker: str) -> Optional[int]:
        """The trading day a company next pays a dividend, or None if it
        pays none.  It goes to whoever holds the shares at the close of the
        day before, so that close is the last moment to own them by."""
        i = self._column(ticker)
        if i >= self.n:
            raise KeyError(f"{ticker!r} is not a company")
        if self._payout[i] <= 0 or self._dividend[i] <= 0:
            return None
        lag = int(self.config.dividend_lag)
        date = self._date(max(self.day, 0))
        year, quarter = date.year, (date.month - 1) // 3
        year, quarter = (year, quarter - 1) if quarter else (year - 1, 3)
        while True:
            day = self._report_day(i, year, quarter) + lag
            if day > self.day:
                return day
            year, quarter = (year, quarter + 1) if quarter < 3 else (year + 1, 0)

    def dividends_today(self) -> dict:
        """The dividends paid this morning: {ticker: dollars per share}.
        They went to whoever held the shares at yesterday's close."""
        return dict(self._plan.dividends) if self._plan is not None else {}

    @property
    def interest_rate(self) -> float:
        """The central bank's interest rate per year, as last announced:
        0.03 is 3%.  It is what cash sitting in an account earns."""
        return self._rate_announced / 100.0

    def reports(self, ticker: str) -> list:
        """A company's earnings reports so far, oldest first."""
        i = self._column(ticker)
        return list(self._reports[i]) if i < self.n else []

    def fundamentals(self, ticker: str) -> Fundamentals:
        """What is publicly known about a company's profits right now."""
        i = self._column(ticker)
        if i >= self.n:
            raise KeyError(f"{ticker!r} is not a company")
        quarters = self._eps_quarters[i]
        eps = round(sum(quarters[-4:]), 2)
        before = sum(quarters[-8:-4])
        day = self.next_report(ticker)
        price = self.price(ticker)
        yearly = round(4.0 * float(self._dividend[i]), 2)
        pays = self.next_dividend(ticker)
        return Fundamentals(
            eps=eps,
            pe=price / eps if eps > 0 else None,
            eps_growth=eps / before - 1.0 if before > 0 else None,
            next_report=day,
            next_report_time=int(self._day_epoch(day)) + _OPEN_SECONDS,
            last_report=self._reports[i][-1] if self._reports[i] else None,
            dividend=yearly,
            dividend_yield=yearly / price if price > 0 else 0.0,
            next_dividend=pays,
            next_dividend_time=None if pays is None else int(self._day_epoch(pays)) + _OPEN_SECONDS,
        )

    # ------------------------------------------------------------ market data

    def _column(self, symbol: str) -> int:
        try:
            return self._col[symbol]
        except KeyError:
            raise KeyError(f"unknown symbol {symbol!r}") from None

    def _day_epoch(self, day):
        k = np.asarray(day) + self._start_offset
        return self._epoch0 + ((k // 5) * 7 + (k % 5)) * 86400

    def company(self, ticker: str) -> Company:
        return self.companies[ticker]

    def price(self, symbol: str) -> float:
        """The most recent price."""
        i = self._column(symbol)
        if self._plan is None:
            return float(self._initial[i])
        return float(self._plan.close[self.minute - 1, i])

    def prices(self) -> dict:
        """The most recent price of every symbol."""
        if self._plan is None:
            row = self._initial
        else:
            row = self._plan.close[self.minute - 1]
        return {s: float(row[i]) for s, i in self._col.items()}

    def last_bar(self, symbol: str) -> Optional[Bar]:
        """The minute bar that was revealed most recently."""
        if self._plan is None:
            return None
        i, m, p = self._column(symbol), self.minute - 1, self._plan
        return Bar(float(p.open[m, i]), float(p.high[m, i]), float(p.low[m, i]),
                   float(p.close[m, i]), float(p.volume[m, i]))

    def closes(self, symbol: str, count: Optional[int] = None) -> np.ndarray:
        """Closing prices of the last `count` finished sessions, oldest first.
        (The quick way to the numbers most indicators are built from.)"""
        i, done = self._column(symbol), self._daily.n
        start = 0 if count is None else max(0, done - int(count))
        return self._daily.close[start:done, i].copy()

    def prev_close(self, symbol: str) -> float:
        """The close of the last finished session before the current one."""
        i = self._column(symbol)
        done = self._daily.n - (1 if self.day_complete else 0)
        if done <= 0:
            return float(self._initial[i])
        return float(self._daily.close[done - 1, i])

    def half_spread(self, ticker: str, price: Optional[float] = None) -> float:
        """Half the gap between the bid and the ask, in dollars."""
        i = self._column(ticker)
        if i >= self.n:
            return 0.0
        if price is None:
            price = self.price(ticker)
        bps = self._spread_bps[i] * self._regime.spread_scale
        return max(0.005, price * bps / 20000.0)

    def quote(self, ticker: str) -> Quote:
        """Where you could sell (bid) and buy (ask) right now."""
        last = self.price(ticker)
        half = self.half_spread(ticker, last)
        bid = max(0.01, round(last - half, 2))
        ask = max(round(last + half, 2), round(bid + 0.01, 2))
        return Quote(bid, ask, last)

    def daily_vol(self, ticker: str) -> float:
        """The stock's typical one-day move in the current regime (0.02 = 2%)."""
        i = self._column(ticker)
        reg = self._regime
        var = ((self._beta[i] * reg.vol) ** 2
               + (self._sector_beta[i] * self.config.sector_vol * reg.idio_scale) ** 2
               + (self._idio[i] * reg.idio_scale) ** 2)
        return math.sqrt(var / TRADING_DAYS)

    def avg_volume(self, ticker: str) -> float:
        return float(self._avg_volume[self._column(ticker)])

    def market_cap(self, ticker: str) -> float:
        """What the whole company is worth at the last price."""
        i = self._column(ticker)
        return float(self._shares[i]) * self.price(ticker)

    def bars(self, symbol: str, timeframe: str = "1d",
             count: Optional[int] = None) -> Bars:
        """Price bars up to this moment, oldest first.

        Timeframes: 1m, 5m, 15m, 30m, 1h, 1d, 1w.  The last bar is still
        forming if its period has not finished.  Minute-level history only
        reaches back `config.intraday_keep_days` days.
        """
        i = self._column(symbol)
        if count is not None and count <= 0:
            empty = np.empty(0)
            return Bars(symbol, timeframe, empty.astype(np.int64), empty, empty,
                        empty, empty, empty)
        if timeframe == "1d":
            days, o, h, l, c, v = self._daily_arrays(i, count)
            t = self._day_epoch(days)
        elif timeframe == "1w":
            days, o, h, l, c, v = self._daily_arrays(
                i, None if count is None else count * 5 + 5)
            week = (days + self._start_offset) // 5
            t, o, h, l, c, v = _aggregate(week, self._day_epoch(days), o, h, l, c, v)
        elif timeframe in _INTRADAY:
            k = _INTRADAY[timeframe]
            per_day = -(-MINUTES // k)
            max_days = None if count is None else -(-count // per_day) + 1
            days, mins, o, h, l, c, v = self._minute_arrays(i, max_days)
            bucket = mins // k
            t = self._day_epoch(days) + _OPEN_SECONDS + bucket * k * 60
            t, o, h, l, c, v = _aggregate(days * 1000 + bucket, t, o, h, l, c, v)
        else:
            raise ValueError(
                f"unknown timeframe {timeframe!r}; use one of "
                f"{', '.join(list(_INTRADAY) + ['1d', '1w'])}")
        if count is not None:
            t, o, h, l, c, v = (x[-count:] for x in (t, o, h, l, c, v))
        return Bars(symbol, timeframe, np.asarray(t, dtype=np.int64),
                    *(np.array(x, dtype=float) for x in (o, h, l, c, v)))

    def _daily_arrays(self, i: int, count: Optional[int]):
        store = self._daily
        done = store.n
        forming = self._plan is not None and 0 < self.minute < MINUTES
        total = done + (1 if forming else 0)
        start = 0 if count is None else max(0, total - count)
        start = min(start, done)
        days = np.arange(start, done)
        cols = [getattr(store, name)[start:done, i] for name in store.FIELDS]
        if forming:
            p, m = self._plan, self.minute
            today = (p.open[0, i], p.high[:m, i].max(), p.low[:m, i].min(),
                     p.close[m - 1, i], p.volume[:m, i].sum())
            days = np.append(days, self.day)
            cols = [np.append(col, x) for col, x in zip(cols, today)]
        return (days, *cols)

    def _minute_arrays(self, i: int, max_days: Optional[int]):
        kept = list(self._intraday)
        if max_days is not None:
            kept = kept[-max_days:]
        parts = {name: [] for name in ("day", "minute") + _DailyStore.FIELDS}
        for day in kept:
            data = self._intraday[day]
            m = self.minute if day == self.day else MINUTES
            if m <= 0:
                continue
            parts["day"].append(np.full(m, day))
            parts["minute"].append(np.arange(m))
            for name in _DailyStore.FIELDS:
                parts[name].append(getattr(data, name)[:m, i])
        if not parts["day"]:
            ints = np.empty(0, dtype=np.int64)
            return (ints, ints, *(np.empty(0) for _ in _DailyStore.FIELDS))
        return tuple(np.concatenate(parts[name])
                     for name in ("day", "minute") + _DailyStore.FIELDS)
