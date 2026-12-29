"""Regenerate marketsim/presets.py from real market history.

The simulator's companies are fictional, but each one borrows the statistical
profile of a real stock: how volatile it is, how strongly it moves with the
market, how much it trades.  This script measures those numbers once from
daily returns and writes them to a plain Python file, so the simulator itself
never needs a network connection.

It also measures how the real stocks behave as a group (how often extreme
days come, how calm and stormy stretches cluster, how much stocks move
together) and saves those figures as `REFERENCE`, the yardstick that
tools/realism.py holds the simulator against.

Run it from the repository root (needs yfinance and pandas):

    python tools/calibrate.py
"""

from __future__ import annotations

import datetime as dt
import math
import pathlib
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from marketsim.engine import MarketConfig, long_run_market_vol  # noqa: E402
from realism import max_drawdown, measure  # noqa: E402

TRADING_DAYS = 252

# Volatility of each sector's shared factor in the engine.  The part of a
# stock's own noise that this factor explains is removed from its
# company-specific volatility below.
SECTOR_VOL = MarketConfig().sector_vol

# Each fictional company and the real stock whose profile it borrows.
#   pe:   its usual price/earnings ratio (invented, typical for its kind)
#   lag:  trading days into each calendar quarter that it reports earnings
#   payout: share of its profit paid to shareholders as dividends (0 = pays none)
#   about: one line on what it does (invented)
PROFILES = [
    dict(ticker="ORBX", name="Orbex Devices", sector="Technology", real="AAPL", pe=30, lag=21, payout=0.15,
         about="Designs phones, laptops and wearables, and sells services to the people who own them."),
    dict(ticker="QBIT", name="Qubit Semiconductor", sector="Technology", real="NVDA", pe=45, lag=37, payout=0.00,
         about="Designs the processors that power data centres, games and artificial intelligence."),
    dict(ticker="SKYF", name="Skyforge Software", sector="Technology", real="MSFT", pe=33, lag=19, payout=0.25,
         about="Sells business software and cloud computing by subscription."),
    dict(ticker="SRCH", name="Searchlight Media", sector="Communication", real="GOOG", pe=24, lag=22, payout=0.00,
         about="Runs a search engine and a video platform, paid for by advertising."),
    dict(ticker="HIVM", name="Hivemind Social", sector="Communication", real="META", pe=26, lag=20, payout=0.00,
         about="Runs social networks and messaging apps, paid for by advertising."),
    dict(ticker="CRTW", name="Cartwheel Commerce", sector="Consumer Discretionary", real="AMZN", pe=40, lag=24, payout=0.00,
         about="Runs an online store with its own delivery network, and rents out cloud computing."),
    dict(ticker="VLTA", name="Voltaic Motors", sector="Consumer Discretionary", real="TSLA", pe=70, lag=16, payout=0.00,
         about="Builds electric cars and home batteries."),
    dict(ticker="BSKT", name="Basket Stores", sector="Consumer Staples", real="WMT", pe=28, lag=34, payout=0.35,
         about="Runs a chain of discount supermarkets."),
    dict(ticker="HELX", name="Helixa Pharma", sector="Health Care", real="LLY", pe=38, lag=26, payout=0.30,
         about="Develops and sells prescription medicines."),
    dict(ticker="WLSP", name="Wellspring Health", sector="Health Care", real="UNH", pe=18, lag=11, payout=0.30,
         about="Sells health insurance and runs clinics."),
    dict(ticker="KSTN", name="Keystone Bank", sector="Financials", real="JPM", pe=13, lag=10, payout=0.35,
         about="A large bank: it lends to households and companies, and trades for clients."),
    dict(ticker="PAYR", name="Payrail", sector="Financials", real="V", pe=28, lag=17, payout=0.20,
         about="Runs a card payment network and takes a small fee on every purchase."),
    dict(ticker="MRDN", name="Meridian Energy", sector="Energy", real="XOM", pe=14, lag=23, payout=0.45,
         about="Produces and refines oil and natural gas."),
    dict(ticker="IRBR", name="Ironbridge Machinery", sector="Industrials", real="CAT", pe=18, lag=14, payout=0.30,
         about="Builds machinery for construction and mining."),
    dict(ticker="TDWU", name="Tidewater Utilities", sector="Utilities", real="NEE", pe=20, lag=18, payout=0.60,
         about="Generates and delivers electricity, much of it from wind and solar."),
]

# Rough market values in $ billions, used only if the share count cannot be
# downloaded.  They only set how large each company is said to be.
FALLBACK_CAP_B = {
    "AAPL": 3500, "NVDA": 4000, "MSFT": 3500, "GOOG": 2800, "META": 1700,
    "AMZN": 2300, "TSLA": 1200, "WMT": 800, "LLY": 800, "UNH": 300,
    "JPM": 800, "V": 650, "XOM": 500, "CAT": 220, "NEE": 150,
}


def main() -> int:
    import yfinance as yf

    reals = [p["real"] for p in PROFILES]
    data = yf.download(reals + ["SPY"], period="max", interval="1d",
                       auto_adjust=True, progress=False)
    close = data["Close"].dropna(how="all")
    volume = data["Volume"]
    # Everything is measured over the years in which all the stocks traded.
    together = close[reals].dropna(how="any")
    if len(together) < 5 * TRADING_DAYS or close["SPY"].dropna().shape[0] < 5 * TRADING_DAYS:
        print("Download failed or too short; presets not changed.", file=sys.stderr)
        return 1

    rets = np.log(together).diff().dropna(how="any").to_numpy()      # (days, stocks)
    n = len(reals)
    # In the simulated world these companies ARE the market, and its index is
    # their plain average.  So each real stock is measured against the plain
    # average of the real ones, not against a wider index.
    basket = np.log(np.exp(rets).mean(axis=1))
    basket_var = float(basket.var()) * TRADING_DAYS
    basket_mean = float(basket.mean()) * TRADING_DAYS
    total_vol = rets.std(axis=0) * math.sqrt(TRADING_DAYS)
    against_basket = np.array([np.cov(rets[:, i], basket)[0, 1] for i in range(n)]) * TRADING_DAYS

    # Each stock is part of the average it is measured against, so some of
    # that co-movement is the stock moving with itself.  Work out the
    # sensitivity to the engine's market shock that reproduces the measured
    # co-movement once that part is set aside.
    market_var = long_run_market_vol() ** 2
    sectors = [p["sector"] for p in PROFILES]
    peers = np.array([sectors.count(s) for s in sectors])
    beta = against_basket / basket_var
    for _ in range(50):
        idio_var = np.maximum(total_vol ** 2 - beta ** 2 * market_var - SECTOR_VOL ** 2,
                              (0.4 * total_vol) ** 2)
        beta = (against_basket - (SECTOR_VOL ** 2 * peers + idio_var) / n) / market_var
    measured_average = float(beta.mean())
    beta = beta / measured_average          # the simulated index must have a beta of exactly 1
    idio_vol = np.sqrt(np.maximum(total_vol ** 2 - beta ** 2 * market_var - SECTOR_VOL ** 2,
                                  (0.4 * total_vol) ** 2))

    rows = []
    for i, profile in enumerate(PROFILES):
        real = profile["real"]
        r = rets[:, i]
        # Long-run edge over the market.  Past out-performance is shrunk hard:
        # a stock that beat the market by 30% a year is not expected to repeat it.
        realized_alpha = float(r.mean() * TRADING_DAYS - beta[i] * basket_mean)
        growth = float(np.clip(0.15 * realized_alpha, -0.02, 0.04))
        price = float(close[real].dropna().iloc[-1])
        avg_volume = float(volume[real].dropna().iloc[-TRADING_DAYS:].mean())
        try:
            shares = float(yf.Ticker(real).fast_info["shares"])
            if not math.isfinite(shares) or shares <= 0:
                raise ValueError
        except Exception:
            shares = FALLBACK_CAP_B[real] * 1e9 / price
        # Busier stocks have tighter bid/ask spreads.
        dollar_volume = avg_volume * price
        spread_bps = float(np.clip(2.0 * (5e9 / dollar_volume) ** 0.3, 1.0, 15.0))

        rows.append(dict(
            ticker=profile["ticker"], name=profile["name"], sector=profile["sector"],
            price=round(price, 2),
            shares=float(f"{shares:.4g}"),
            beta=round(float(beta[i]), 2),
            idio_vol=round(float(idio_vol[i]), 3),
            avg_volume=float(f"{avg_volume:.3g}"),
            growth=round(growth, 3),
            spread_bps=round(spread_bps, 1),
            pe=float(profile["pe"]),
            report_lag=int(profile["lag"]),
            payout=float(profile["payout"]),
            about=profile["about"],
        ))
        print(f"{profile['ticker']:5s} <- {real:5s} beta={against_basket[i] / basket_var:5.2f}->{beta[i]:5.2f} "
              f"total_vol={total_vol[i]:5.3f} idio={idio_vol[i]:5.3f} "
              f"alpha={realized_alpha:+.3f} growth={growth:+.3f} "
              f"price={price:8.2f} cap=${shares * price / 1e9:7.0f}B spread={spread_bps:.1f}bps")

    first, last = together.index[0].date(), together.index[-1].date()
    print(f"measured {first} to {last} ({len(rets)} days): the average of the {n} stocks moved "
          f"{math.sqrt(basket_var):.3f} a year; the engine's market shock moves "
          f"{math.sqrt(market_var):.3f}; betas averaged {measured_average:.3f} before rescaling")

    # How the real stocks behave as a group, for tools/realism.py.
    reference = {k: round(v, 4) for k, v in measure(rets, basket).items()}
    # A handful of giant winners says little about a typical market's
    # long-run fortunes, so those figures come from the wide US market.
    spy = np.log(close["SPY"].dropna()).diff().dropna().to_numpy()
    years = np.array([spy[k:k + TRADING_DAYS].sum()
                      for k in range(0, len(spy) - TRADING_DAYS + 1, TRADING_DAYS)])
    decade = 10 * TRADING_DAYS
    reference["index_year_return"] = round(float(np.expm1(years).mean()), 4)
    reference["index_up_years"] = round(float((years > 0).mean()), 4)
    reference["index_drawdown_10y"] = round(float(np.median(
        [max_drawdown(spy[k:k + decade]) for k in range(0, len(spy) - decade + 1, 63)])), 4)
    # These stocks were chosen because they became giants: together they grew
    # far faster than the market usually does, which made their falls
    # shallower than an ordinary stock's.  Measure the falls again with that
    # extra growth taken out.
    extra = float(basket.mean() - spy.mean())
    raw_beta = against_basket / basket_var
    reference["stock_drawdown_10y"] = round(float(np.median(
        [max_drawdown(rets[:decade, i] - raw_beta[i] * extra) for i in range(n)])), 4)
    reference["source"] = (
        f"the {n} real stocks the companies are modelled on, {first} to {last}. Yearly returns, "
        f"up years and the index's 10-year fall are for the wide US market since "
        f"{close['SPY'].dropna().index[0].year}; the stocks' 10-year fall is measured after taking out "
        f"the growth these particular stocks had beyond the wide market's usual pace")

    out = pathlib.Path(__file__).resolve().parent.parent / "marketsim" / "presets.py"
    lines = [
        '"""Company presets for the simulator.',
        "",
        "GENERATED by tools/calibrate.py.  To change the numbers, edit that script",
        "and run it again.  The companies are fictional; each borrows the measured",
        "volatility, market sensitivity and trading volume of a real large company.",
        '"""',
        "",
        f'CALIBRATED_ON = "{dt.date.today().isoformat()}"',
        f"MARKET_VOL = {math.sqrt(basket_var):.3f}  # how much the average of the real stocks moves in a year",
        "",
        "COMPANIES = [",
    ]
    for row in rows:
        body = ", ".join(f"{k}={v!r}" for k, v in row.items())
        lines.append(f"    dict({body}),")
    lines.append("]")
    lines += ["", "# How the real stocks behave, measured the way tools/realism.py measures",
              "# the simulator.  The engine is tuned towards these.", "REFERENCE = {"]
    lines += [f"    {key!r}: {value!r}," for key, value in reference.items()]
    lines.append("}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
