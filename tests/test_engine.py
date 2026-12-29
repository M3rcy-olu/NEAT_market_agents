import datetime as dt

import numpy as np
import pytest

from marketsim import MINUTES, TRADING_DAYS, Company, Market, MarketConfig, Regime, headlines

STEADY = Regime("steady", 0.08, 0.15, 1e12, (("steady", 1.0),))
KINDS = {"news", "earnings", "sector_news", "market_news", "rates", "jobs", "inflation",
         "dividend"}


def plain(**changes) -> MarketConfig:
    """A market with no storms, no news and no earnings: every day alike."""
    settings = dict(regimes=(STEADY,), vol_swing=0, vol_jitter=0, vol_fright=0,
                    company_vol_swing=0, company_vol_jitter=0, news_per_year=0,
                    sector_news_per_year=0, market_news_per_year=0,
                    macro_events=False, earnings=False)
    settings.update(changes)
    return MarketConfig(**settings)


def daily_log_returns(market, symbols):
    return np.column_stack(
        [np.diff(np.log(market.bars(s, "1d").close)) for s in symbols])


def size_follows_size(returns, lag=1):
    """How strongly a big day predicts another big day (0 = not at all)."""
    size = np.abs(returns) - np.abs(returns).mean()
    return float((size[lag:] * size[:-lag]).sum() / (size * size).sum())


def fat_tails(returns):
    """0 for a bell curve; higher means more extreme days."""
    x = returns - returns.mean()
    return float((x ** 4).mean() / (x ** 2).mean() ** 2 - 3.0)


@pytest.fixture(scope="module")
def six_years():
    """Six model years: 1512 trading days, which is a little under six
    calendar years because a model year has no holidays."""
    return Market(seed=31, warmup_days=6 * TRADING_DAYS)


def months_between(first: dt.date, last: dt.date):
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        yield year, month
        year, month = (year, month + 1) if month < 12 else (year + 1, 1)


def nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    """The n-th (0 = first) Monday (0) ... Friday (4) of a month."""
    first = dt.date(year, month, 1)
    return first + dt.timedelta(days=(weekday - first.weekday()) % 7 + 7 * n)


def test_same_seed_gives_the_same_market():
    a = Market(seed=11, warmup_days=30)
    b = Market(seed=11, warmup_days=30)
    for symbol in a.symbols:
        assert np.array_equal(a.bars(symbol, "1d").close, b.bars(symbol, "1d").close)
        assert np.array_equal(a.bars(symbol, "1m").volume, b.bars(symbol, "1m").volume)
    assert a.events == b.events
    assert a.fundamentals("ORBX") == b.fundamentals("ORBX")
    c = Market(seed=12, warmup_days=30)
    assert not np.array_equal(a.bars("ORBX", "1d").close, c.bars("ORBX", "1d").close)


def test_how_you_step_does_not_change_the_market():
    by_day = Market(seed=3, warmup_days=3)
    by_day.step_day(2)

    in_one_call = Market(seed=3, warmup_days=3)
    in_one_call.step(2 * MINUTES)

    by_minute = Market(seed=3, warmup_days=3)
    calls = []
    by_minute.subscribe(lambda m: calls.append(m.tick))   # forces minute steps
    for _ in range(2 * MINUTES):
        by_minute.step()

    assert len(calls) == 2 * MINUTES
    for other in (in_one_call, by_minute):
        assert (other.day, other.minute) == (by_day.day, by_day.minute)
        for symbol in by_day.symbols:
            for timeframe in ("1m", "1d"):
                x, y = by_day.bars(symbol, timeframe), other.bars(symbol, timeframe)
                assert np.array_equal(x.close, y.close)
                assert np.array_equal(x.high, y.high)
                assert np.array_equal(x.time, y.time)
        assert other.events == by_day.events


def test_bars_are_well_formed_on_every_timeframe():
    market = Market(seed=5, warmup_days=40)
    market.step(123)   # leave a bar half-formed
    for symbol in market.symbols:
        for timeframe in ("1m", "5m", "15m", "30m", "1h", "1d", "1w"):
            b = market.bars(symbol, timeframe)
            assert len(b) > 0
            assert (b.low > 0).all()
            assert (b.high >= np.maximum(b.open, b.close)).all()
            assert (b.low <= np.minimum(b.open, b.close)).all()
            assert (b.volume >= 0).all()
            assert (np.diff(b.time) > 0).all()


def test_a_collapsing_stock_never_goes_below_a_cent():
    wild = Company("WILD", "Wild Penny", "Junk", price=0.05, shares=1e6, beta=3.0,
                   idio_vol=3.0, avg_volume=1e6, growth=-0.5)
    market = Market([wild], seed=1, warmup_days=TRADING_DAYS)
    b = market.bars("WILD", "1d")
    assert b.low.min() >= 0.01
    assert np.isfinite(b.close).all()


def test_minutes_join_up_but_days_open_with_a_gap():
    market = Market(seed=7, warmup_days=20)
    b = market.bars("ORBX", "1m")
    opens = b.open.reshape(-1, MINUTES)
    closes = b.close.reshape(-1, MINUTES)
    # within a day each minute opens where the last one closed
    assert np.array_equal(opens[:, 1:], closes[:, :-1])
    # across days the open is usually somewhere else
    gaps = opens[1:, 0] != closes[:-1, -1]
    assert gaps.mean() > 0.8


def test_daily_and_hourly_bars_are_built_from_the_minutes():
    market = Market(seed=8, warmup_days=3)
    minute = market.bars("KSTN", "1m")
    daily = market.bars("KSTN", "1d")
    assert len(minute) == 3 * MINUTES and len(daily) == 3
    o = minute.open.reshape(3, MINUTES)
    assert np.array_equal(daily.open, o[:, 0])
    assert np.array_equal(daily.high, minute.high.reshape(3, MINUTES).max(axis=1))
    assert np.array_equal(daily.low, minute.low.reshape(3, MINUTES).min(axis=1))
    assert np.array_equal(daily.close, minute.close.reshape(3, MINUTES)[:, -1])
    assert np.array_equal(daily.volume, minute.volume.reshape(3, MINUTES).sum(axis=1))

    assert len(market.bars("KSTN", "5m")) == 3 * 78
    hourly = market.bars("KSTN", "1h")
    assert len(hourly) == 3 * 7          # six full hours and a last half hour
    assert hourly.open[0] == minute.open[0]
    assert hourly.close[0] == minute.close[59]
    assert hourly.volume.sum() == minute.volume.sum()
    assert len(market.bars("KSTN", "1m", count=10)) == 10
    assert np.array_equal(market.bars("KSTN", "5m", count=4).close,
                          market.bars("KSTN", "5m").close[-4:])


def test_nothing_from_the_rest_of_the_day_is_visible():
    market = Market(seed=9, warmup_days=2)
    market.step(100)
    assert (market.day, market.minute) == (2, 100)
    assert not market.day_complete
    minute = market.bars("ORBX", "1m")
    assert len(minute) == 2 * MINUTES + 100
    daily = market.bars("ORBX", "1d")
    assert len(daily) == 3
    assert daily.close[-1] == minute.close[-1] == market.price("ORBX")
    assert daily.high[-1] == minute.high[-100:].max()
    forming_volume = daily.volume[-1]

    market.step_day()
    assert market.day_complete and market.day == 2
    finished = market.bars("ORBX", "1d")
    assert len(finished) == 3
    assert finished.volume[-1] > forming_volume
    assert finished.high[-1] >= daily.high[-1]


def test_stocks_move_together_only_partly():
    market = Market(seed=21, warmup_days=3 * TRADING_DAYS)
    corr = np.corrcoef(daily_log_returns(market, market.tickers), rowvar=False)
    pairs = corr[np.triu_indices_from(corr, k=1)]
    assert 0.10 < pairs.mean() < 0.70
    assert pairs.max() < 0.95


def test_stocks_in_one_sector_move_together_more():
    def co(ticker, sector):
        return Company(ticker, ticker, sector, price=100, shares=1e9, beta=1.0,
                       idio_vol=0.15, avg_volume=1e7)

    companies = [co("AAA", "X"), co("BBB", "X"), co("CCC", "Y"), co("DDD", "Y")]
    market = Market(companies, seed=4, config=plain(sector_vol=0.12),
                    warmup_days=4 * TRADING_DAYS)
    corr = np.corrcoef(daily_log_returns(market, market.tickers), rowvar=False)
    same = (corr[0, 1] + corr[2, 3]) / 2
    different = (corr[0, 2] + corr[0, 3] + corr[1, 2] + corr[1, 3]) / 4
    assert same > different + 0.08


def expected_vol(company, config):
    return np.sqrt((company.beta * STEADY.vol) ** 2 + config.sector_vol ** 2
                   + company.idio_vol ** 2)


def test_volatility_matches_the_settings():
    config = plain()
    market = Market(seed=6, config=config, warmup_days=5 * TRADING_DAYS)
    assert market.events == []
    realized = daily_log_returns(market, market.tickers).std(axis=0) * np.sqrt(TRADING_DAYS)
    for ticker, measured in zip(market.tickers, realized):
        expected = expected_vol(market.company(ticker), config)
        assert measured == pytest.approx(expected, rel=0.10), ticker
        assert market.daily_vol(ticker) == pytest.approx(expected / np.sqrt(TRADING_DAYS))


def test_storms_news_and_earnings_leave_the_yearly_total_alone():
    # Calm and stormy stretches, news jumps and earnings gaps change WHEN a
    # stock moves, not how much it moves over the years.
    config = MarketConfig(regimes=(STEADY,))
    ratios = []
    for seed in (6, 7):
        market = Market(seed=seed, config=config, warmup_days=8 * TRADING_DAYS)
        realized = daily_log_returns(market, market.tickers).std(axis=0) * np.sqrt(TRADING_DAYS)
        ratios += [measured / expected_vol(market.company(ticker), config)
                   for ticker, measured in zip(market.tickers, realized)]
    assert np.mean(ratios) == pytest.approx(1.0, abs=0.08)
    assert 0.7 < min(ratios) and max(ratios) < 1.4


def test_calm_and_stormy_stretches_and_extreme_days(six_years):
    index = daily_log_returns(six_years, [six_years.index_symbol])[:, 0]
    stock = daily_log_returns(six_years, ["ORBX"])[:, 0]
    assert size_follows_size(index) > 0.10          # big days cluster...
    assert size_follows_size(index, lag=20) > 0.03  # ...for weeks
    assert fat_tails(index) > 1.5                   # more extreme days than a bell curve
    assert fat_tails(stock) > 2.0
    assert np.abs(index).max() > 4.5 * index.std()

    tame = Market(seed=31, config=plain(), warmup_days=6 * TRADING_DAYS)
    flat = daily_log_returns(tame, [tame.index_symbol])[:, 0]
    assert abs(size_follows_size(flat)) < 0.07
    assert fat_tails(flat) < 0.6


def test_falls_stir_up_more_turbulence_than_rises(six_years):
    index = daily_log_returns(six_years, [six_years.index_symbol])[:, 0]
    after_fall = np.abs(index[1:][index[:-1] < -0.01]).mean()
    after_rise = np.abs(index[1:][index[:-1] > 0.01]).mean()
    assert after_fall > 1.1 * after_rise


def test_regimes_change_on_ordinary_days():
    market = Market(seed=2, warmup_days=12 * TRADING_DAYS)
    history = np.array(market.regime_history)
    assert set(history) == {"bull", "sideways", "bear"}
    changes = np.flatnonzero(history[1:] != history[:-1]) + 1
    assert len(changes) >= 5
    assert any(day % TRADING_DAYS != 0 for day in changes)

    index = np.diff(np.log(market.bars(market.index_symbol, "1d").close))
    bull = index[history[1:] == "bull"].mean()
    bear = index[history[1:] == "bear"].mean()
    assert bull > 0 > bear
    assert index[history[1:] == "bear"].std() > index[history[1:] == "bull"].std()


def test_starting_regime_can_be_chosen():
    assert Market(seed=1, warmup_days=0, initial_regime="bear").regime == "bear"


def test_index_moves_by_the_average_of_all_companies():
    market = Market(seed=13, warmup_days=120)
    closes = np.column_stack([market.bars(t, "1d").close for t in market.tickers])
    # A dividend is part of what a company returned that day.
    paid = np.zeros_like(closes)
    for event in market.events:
        if event.kind == "dividend":
            paid[event.day, market.tickers.index(event.symbol)] = event.detail["amount"]
    assert np.count_nonzero(paid) >= 10
    average_move = ((closes[1:] + paid[1:]) / closes[:-1]).mean(axis=1)
    index = market.bars(market.index_symbol, "1d").close
    assert index[1:] / index[:-1] == pytest.approx(average_move, abs=2e-4)
    prices_only = (closes[1:] / closes[:-1]).mean(axis=1)
    assert np.prod(index[1:] / index[:-1]) > np.prod(prices_only) * 1.001
    assert market.market_cap("ORBX") == pytest.approx(
        market.company("ORBX").shares * market.price("ORBX"))


def test_news_is_only_listed_after_it_happens():
    config = MarketConfig(news_per_year=400.0)
    market = Market(seed=17, config=config, warmup_days=0)
    seen = 0
    for _ in range(2 * MINUTES):
        market.step()
        for event in market.events[seen:]:
            assert (event.day, event.minute) < (market.day, market.minute)
        seen = len(market.events)
    assert seen > 20
    assert any(e.minute == -1 for e in market.events)      # some overnight
    assert any(e.minute >= 0 for e in market.events)       # some during the day
    assert market.events == sorted(market.events, key=lambda e: (e.day, e.minute))


def test_news_moves_the_price_and_the_volume():
    # A typical item here is worth three ordinary days of the company's own movement.
    loud = plain(news_per_year=60.0, news_impact=3.0, news_overnight_prob=0.0, news_echo=0.0)
    a = Market(seed=5, config=plain(), warmup_days=TRADING_DAYS)
    b = Market(seed=5, config=loud, warmup_days=TRADING_DAYS)
    spread_a = daily_log_returns(a, ["ORBX"]).std()
    spread_b = daily_log_returns(b, ["ORBX"]).std()
    assert spread_b > 1.2 * spread_a
    # More shares change hands on the days the news lands.
    volume = b.bars("ORBX", "1d").volume
    news_days = np.zeros(len(volume), dtype=bool)
    news_days[[e.day for e in b.events if e.symbol == "ORBX"]] = True
    assert news_days.sum() > 20
    assert volume[news_days].mean() > 1.3 * volume[~news_days].mean()

    # Each item is a jump in the minute it lands, in the direction it says.
    minutes = b.bars("ORBX", "1m")
    news = [e for e in b.events if e.symbol == "ORBX" and e.day > b.day - 25]
    assert len(news) >= 3
    usual = np.abs(np.log(minutes.close / minutes.open)).mean()
    for event in news:
        at = int(np.searchsorted(minutes.time, event.time))
        move = np.log(minutes.close[at] / minutes.open[at])
        assert np.sign(move) == np.sign(event.impact)
        assert abs(move) > 5 * usual
        assert move == pytest.approx(event.impact, abs=6 * usual)


def test_part_of_a_news_move_arrives_afterwards():
    def moves(echo):
        config = plain(news_per_year=40.0, news_impact=6.0, news_overnight_prob=0.0, news_echo=echo)
        market = Market(seed=5, config=config, warmup_days=25)
        out = []
        for event in market.events:
            if event.minute > MINUTES - 100:
                continue
            minutes = market.bars(event.symbol, "1m")
            at = int(np.searchsorted(minutes.time, event.time))
            first = np.log(minutes.close[at] / minutes.open[at])
            later = np.log(minutes.close[at + 90] / minutes.close[at])
            out.append((first / event.impact, later / event.impact))
        return np.array(out)

    at_once, split = moves(0.0), moves(0.5)
    assert len(split) >= 20
    assert at_once[:, 0].mean() == pytest.approx(1.0, abs=0.1)
    assert split[:, 0].mean() == pytest.approx(0.5, abs=0.1)     # half lands at once
    assert split[:, 1].mean() == pytest.approx(0.5, abs=0.2)     # the rest within 90 minutes


# ------------------------------------------------------------------ headlines

def test_every_event_has_a_readable_headline(six_years):
    events = six_years.events
    assert {e.kind for e in events} == KINDS
    seen = set()
    for event in events:
        text = event.headline
        assert text and text[0].isupper() and "{" not in text and "}" not in text, text
        assert "  " not in text and "s's" not in text, text
        seen.add(text)
        if event.kind in ("news", "earnings"):
            assert six_years.company(event.symbol).name in text, text
        if event.kind == "sector_news":
            assert event.sector in six_years.sectors and event.symbol is None
    assert len(seen) > 200                       # plenty of different wording


def test_headlines_say_which_way_the_price_went(six_years):
    for event in six_years.events:
        text, detail = event.headline, event.detail
        if event.kind == "earnings":
            if "beats profit forecasts" in text:
                assert detail["surprise"] > 0
            if "misses profit forecasts" in text or "falls well short" in text:
                assert detail["surprise"] < 0
            if "raises its outlook" in text:
                assert detail["outlook"] == 1
            if "cuts its outlook" in text or "lowers its outlook" in text:
                assert detail["outlook"] == -1
        if event.kind == "inflation":
            assert ("below forecasts" in text) == (event.impact > 0), text
        if event.kind == "jobs" and "more than forecast" in text:
            assert event.impact > 0, text

    # Good and bad news, mild and strong, each have their own wording.
    company = six_years.company("ORBX")
    for variant in range(12):
        texts = {headlines.company_news("ORBX", company.name, company.sector, strength, variant)
                 for strength in (-4.0, -1.0, 1.0, 4.0)}
        assert len(texts) == 4
    strong = [e for e in six_years.events if e.kind == "news" and abs(e.strength) > 3.5]
    mild = [e for e in six_years.events if e.kind == "news" and abs(e.strength) < 1.5]
    assert np.mean([abs(e.impact) for e in strong]) > 2 * np.mean([abs(e.impact) for e in mild])


# ------------------------------------------------------------------- earnings

def test_every_company_reports_four_times_a_year(six_years):
    for ticker in six_years.tickers:
        reports = six_years.reports(ticker)
        assert len(reports) in (23, 24), ticker     # the sixth year is not quite over
        assert reports[0].quarter == "Q4 2023" and reports[4].quarter == "Q4 2024"
        gaps = np.diff([r.day for r in reports])
        assert gaps.min() > 55 and gaps.max() < 75        # about 13 weeks apart
        lag = six_years.company(ticker).report_lag
        for report in reports[:4]:
            date = dt.datetime.fromtimestamp(report.time, dt.timezone.utc).date()
            quarter_start = dt.date(date.year, 3 * ((date.month - 1) // 3) + 1, 1)
            assert lag <= np.busday_count(quarter_start, date) <= lag + 1
    assert six_years.reports(six_years.index_symbol) == []


def test_report_dates_are_known_but_results_are_not():
    market = Market(seed=4, warmup_days=5)
    coming = [item for item in market.calendar(80) if item.kind == "earnings"]
    assert {item.symbol for item in coming} == set(market.tickers)
    first = coming[0]
    assert first.day == market.next_report(first.symbol) > market.day
    assert first.minute == -1 and "reports Q4 2023 results" in first.title

    market.step_day(first.day - market.day - 1)            # the evening before
    before = market.fundamentals(first.symbol)
    assert market.reports(first.symbol) == [] and before.last_report is None
    assert before.next_report == first.day
    assert not any(e.kind == "earnings" and e.symbol == first.symbol for e in market.events)
    assert market.calendar(0) == []                        # nothing later today

    market.step()                                          # the next day opens
    report = market.reports(first.symbol)[-1]
    after = market.fundamentals(first.symbol)
    assert report.day == first.day == market.day and after.last_report == report
    assert after.next_report > first.day + 55
    assert after.eps != before.eps
    event = [e for e in market.events if e.kind == "earnings" and e.symbol == first.symbol][-1]
    assert event.minute == -1 and event.detail["eps"] == report.eps
    assert report.surprise == pytest.approx(report.eps / report.estimate - 1)
    # the jump is in the opening price
    day = market.bars(first.symbol, "1d", count=2)
    assert np.log(day.open[-1] / day.close[-2]) == pytest.approx(report.move, abs=0.02)


def test_earnings_days_are_big_days(six_years):
    report_gaps, other_gaps, volume_lift, surprises = [], [], [], []
    for ticker in six_years.tickers:
        bars = six_years.bars(ticker, "1d")
        gaps = np.abs(np.log(bars.open[1:] / bars.close[:-1]))
        days = np.array([r.day for r in six_years.reports(ticker) if r.day > 30])
        mask = np.zeros(len(gaps), dtype=bool)
        mask[days - 1] = True
        report_gaps.append(gaps[mask].mean())
        other_gaps.append(np.median(gaps[~mask]))
        volume_lift += [bars.volume[d] / np.median(bars.volume[d - 30:d]) for d in days]
        surprises += [(r.surprise, r.move) for r in six_years.reports(ticker)]
    assert np.mean(report_gaps) > 3 * np.mean(other_gaps)
    assert np.median(volume_lift) > 1.5

    surprise, move = np.array(surprises).T
    assert move[surprise > 0.03].mean() > 0 > move[surprise < -0.03].mean()
    assert np.corrcoef(surprise, move)[0, 1] > 0.3
    assert 0.5 < (surprise > 0).mean() < 0.8          # small beats are the norm


def carries_on(market: Market) -> list:
    """For each sizeable earnings jump: did the price go on the same way over
    the following six weeks?"""
    same_way = []
    for ticker in market.tickers:
        closes = market.bars(ticker, "1d").close
        for report in market.reports(ticker):
            if report.day + 30 < len(closes) and abs(report.move) > 0.03:
                later = np.log(closes[report.day + 30] / closes[report.day])
                same_way.append(np.sign(later) == np.sign(report.move))
    return same_way


def test_the_price_drifts_on_after_an_earnings_surprise():
    # With nothing else going on, and earnings made to matter more than usual
    # so that they stand out from ordinary trading: the move that starts at
    # the open of a report day carries on in the same direction afterwards.
    # (`move` is the jump at the open: here half of what the report is worth.)
    def market(drift: float) -> Market:
        config = plain(earnings=True, earnings_impact=10.0, earnings_drift=drift, value_pull=0.0)
        return Market(seed=8, config=config, warmup_days=3 * TRADING_DAYS)

    drifting = carries_on(market(0.5))
    assert len(drifting) > 60 and np.mean(drifting) > 0.65
    at_once = carries_on(market(0.0))               # all of it lands at the open: a coin toss after
    assert len(at_once) > 60 and 0.4 < np.mean(at_once) < 0.6


def test_fundamentals_add_up(six_years):
    for ticker in six_years.tickers:
        facts = six_years.fundamentals(ticker)
        reports = six_years.reports(ticker)
        assert facts.eps == pytest.approx(sum(r.eps for r in reports[-4:]), abs=0.011)
        assert facts.pe == pytest.approx(six_years.price(ticker) / facts.eps)
        year_before = sum(r.eps for r in reports[-8:-4])
        assert facts.eps_growth == pytest.approx(facts.eps / year_before - 1, abs=0.01)
        assert facts.last_report == reports[-1]
        assert facts.next_report > six_years.day
    with pytest.raises(KeyError):
        six_years.fundamentals(six_years.index_symbol)


def test_prices_and_profits_stay_within_sight_of_each_other(six_years):
    # After six years a share still costs a sensible multiple of its profit.
    relative = []
    for ticker in six_years.tickers:
        facts = six_years.fundamentals(ticker)
        assert facts.eps > 0, ticker
        relative.append(facts.pe / six_years.company(ticker).pe)
    assert 0.6 < np.median(relative) < 1.6
    assert 0.15 < min(relative) and max(relative) < 6.0


# ------------------------------------------------------------------ dividends

def test_dividends_are_paid_a_set_time_after_each_report(six_years):
    market, lag = six_years, six_years.config.dividend_lag
    paid = [e for e in market.events if e.kind == "dividend"]
    payers = {c.ticker for c in market.companies.values() if c.payout > 0}
    assert {e.symbol for e in paid} == payers and 5 <= len(payers) < len(market.tickers)
    gaps, plain_gaps, rises, cuts = [], [], 0, 0
    for ticker in payers:
        mine = [e for e in paid if e.symbol == ticker]
        assert 22 <= len(mine) <= 24, ticker                   # four a year
        reports = {r.day: r for r in market.reports(ticker)}
        days = market.bars(ticker, "1d")
        for event in mine:
            amount = event.detail["amount"]
            assert event.minute == -1 and event.impact < 0 and event.strength == 0
            assert amount > 0 and round(amount, 2) == amount
            assert f"${amount:,.2f} a share" in event.headline
            if event.day - lag in reports:                    # the first follows a report before day 0
                assert reports[event.day - lag].dividend == amount
            before = days.close[event.day - 1]
            plain_gaps.append(days.open[event.day] / before - 1)
            gaps.append((days.open[event.day] + amount) / before - 1)
        amounts = [e.detail["amount"] for e in mine]
        rises += sum(b > a for a, b in zip(amounts, amounts[1:]))
        cuts += sum(b < a for a, b in zip(amounts, amounts[1:]))
    # The share opens lower by what was paid, and by no more than that.
    assert np.mean(plain_gaps) < -0.002 and abs(np.mean(gaps)) < 0.0015
    assert rises > 5 * max(cuts, 1)                           # companies hate to cut one


def test_what_is_known_about_a_dividend(six_years):
    market = six_years
    for ticker in market.tickers:
        facts, company = market.fundamentals(ticker), market.company(ticker)
        if company.payout == 0:
            assert facts.dividend == 0 and facts.dividend_yield == 0
            assert facts.next_dividend is None and market.next_dividend(ticker) is None
            continue
        assert facts.dividend == pytest.approx(4 * market.reports(ticker)[-1].dividend)
        assert facts.dividend_yield == pytest.approx(facts.dividend / market.price(ticker))
        assert 0.001 < facts.dividend_yield < 0.12, ticker
        assert market.day < facts.next_dividend <= market.day + 70
        assert market.date_of(facts.next_dividend) == dt.datetime.fromtimestamp(
            facts.next_dividend_time, dt.timezone.utc).date()
    with pytest.raises(KeyError):
        market.next_dividend(market.index_symbol)


def test_the_calendar_gives_a_dividends_amount_once_it_is_declared():
    market = Market(seed=5, warmup_days=0)
    lag = market.config.dividend_lag
    report = market.next_report("KSTN")
    market.step_day(report)                            # the evening before the report
    assert market.day == report - 1
    ahead = [i for i in market.calendar(lag + 1) if i.kind == "dividend" and i.symbol == "KSTN"]
    assert len(ahead) == 1 and ahead[0].day == report + lag
    assert ahead[0].amount is None and ahead[0].minute == -1
    assert market.next_dividend("KSTN") == report + lag

    market.step(1)                                     # the report is out
    declared = market.reports("KSTN")[-1].dividend
    listed = [i for i in market.calendar(lag) if i.kind == "dividend" and i.symbol == "KSTN"]
    assert [i.amount for i in listed] == [declared] and declared > 0
    assert market.dividends_today() == {} or "KSTN" not in market.dividends_today()

    market.step_day(lag)                               # the close before it is paid
    assert not any(e.kind == "dividend" and e.symbol == "KSTN" for e in market.events)
    market.step(1)
    assert market.dividends_today()["KSTN"] == declared
    assert market.events[-1].kind == "dividend" or any(
        e.kind == "dividend" and e.symbol == "KSTN" and e.day == market.day for e in market.events)
    assert market.next_dividend("KSTN") > market.day + 40
    assert not any(i.kind == "dividend" and i.symbol == "KSTN" for i in market.calendar(5))


def test_dividends_can_be_switched_off():
    market = Market(seed=4, config=MarketConfig(dividends=False), warmup_days=130)
    assert not any(e.kind == "dividend" for e in market.events)
    assert not any(i.kind == "dividend" for i in market.calendar(60))
    assert all(market.fundamentals(t).dividend == 0 for t in market.tickers)
    assert all(r.dividend == 0 for r in market.reports("KSTN"))
    with pytest.raises(ValueError):
        Market(companies=[Company("AAA", "Aaa", "Tech", 50.0, 1e9, 1.0, 0.2, 1e6, payout=1.5)],
               warmup_days=0)


def test_earnings_can_be_switched_off():
    market = Market(seed=4, config=MarketConfig(earnings=False, macro_events=False), warmup_days=80)
    assert not any(e.kind in ("earnings", "rates", "jobs", "inflation") for e in market.events)
    assert market.calendar(60) == []


# --------------------------------------------------------- economic calendar

def test_economic_announcements_keep_to_their_calendar(six_years):
    by_kind = {kind: [e for e in six_years.events if e.kind == kind]
               for kind in ("jobs", "inflation", "rates")}
    start, today = dt.date(2024, 1, 1), six_years.date
    months = list(months_between(start, today))
    due = lambda weekday, n, only=range(1, 13): sum(      # noqa: E731
        nth_weekday(y, m, weekday, n) <= today for y, m in months if m in only)
    assert len(by_kind["jobs"]) == due(4, 0) > 65              # the first Friday of every month
    assert len(by_kind["inflation"]) == due(1, 1) > 65         # the second Tuesday
    assert len(by_kind["rates"]) == due(2, 2, (1, 3, 5, 6, 7, 9, 11, 12)) > 40   # eight a year
    for kind, weekday, week, minute in (("jobs", 4, 0, -1), ("inflation", 1, 1, -1), ("rates", 2, 2, 270)):
        for event in by_kind[kind]:
            date = dt.datetime.fromtimestamp(event.time, dt.timezone.utc)
            assert date.weekday() == weekday and (date.day - 1) // 7 == week
            assert event.minute == minute and event.symbol is None
    assert all((e.time % 86400) == 14 * 3600 for e in by_kind["rates"])
    assert {e.detail["action"] for e in by_kind["rates"]} == {"cut", "hold", "raise"}
    rates = [e.detail["rate"] for e in by_kind["rates"]]
    assert min(rates) >= 0.25 and max(rates) <= 8.0
    assert all(0 < e.detail["inflation"] < 12 for e in by_kind["inflation"])


def test_the_interest_rate_is_the_one_last_announced():
    market = Market(seed=2, warmup_days=0)
    assert market.interest_rate == pytest.approx(0.03)
    changes = 0
    for _ in range(16):                                # two years of decisions
        decision = next(i for i in market.calendar(80) if i.kind == "rates")
        if decision.day > market.day + 1:
            market.step_day(decision.day - 1 - market.day)
        market.step(269)                               # 13:59 on the day
        before = market.interest_rate
        market.step(2)                                 # 14:01
        event = market.events[-1]
        assert event.kind == "rates"
        assert market.interest_rate == pytest.approx(event.detail["rate"] / 100)
        moved = {"cut": -0.0025, "hold": 0.0, "raise": 0.0025}[event.detail["action"]]
        assert market.interest_rate - before == pytest.approx(moved)
        changes += moved != 0
        market.step_day()
    assert changes >= 2


def test_the_calendar_lists_only_what_is_still_to_come():
    market = Market(seed=1, warmup_days=0)
    listed = market.calendar(40)
    assert [(i.day, i.minute) for i in listed] == sorted((i.day, i.minute) for i in listed)
    decision = next(i for i in listed if i.kind == "rates")
    assert decision.minute == 270 and decision.time % 86400 == 14 * 3600
    market.step_day(decision.day)                      # the evening before
    market.step(200)                                   # 12:50 on the day
    today = [i for i in market.calendar(0) if i.kind == "rates"]
    assert today == [decision]
    assert not any(e.kind == "rates" for e in market.events)
    market.step(71)                                    # 14:01
    assert not any(i.kind == "rates" for i in market.calendar(0))
    assert [e.kind for e in market.events if e.day == market.day and e.kind == "rates"] == ["rates"]
    # everything that was listed in advance really happened, on its day
    market.step_day(41 - market.day)
    happened = {(e.day, e.kind, e.symbol) for e in market.events}
    for item in listed:
        assert (item.day, item.kind, item.symbol) in happened


def test_calendar_skips_weekends():
    market = Market(seed=1, warmup_days=10)
    times = market.bars("ORBX", "1d").time
    days = (times // 86400 + 3) % 7          # 0 = Monday
    assert list(days) == [0, 1, 2, 3, 4, 0, 1, 2, 3, 4]
    first_minute = market.bars("ORBX", "1m").time[0]
    assert first_minute % 86400 == 9 * 3600 + 30 * 60


def test_quote_brackets_the_last_price():
    market = Market(seed=1, warmup_days=5)
    for ticker in market.tickers:
        q = market.quote(ticker)
        assert q.bid < q.ask
        assert q.bid <= q.last <= q.ask
        assert q.ask - q.bid < 0.01 * q.last


def test_listeners_can_unsubscribe():
    market = Market(seed=1, warmup_days=1)
    calls = []
    stop = market.subscribe(lambda m: calls.append(m.tick))
    market.step(5)
    stop()
    market.step(5)
    assert len(calls) == 5


def test_idle_listeners_are_still_told_about_every_close():
    market = Market(seed=1, warmup_days=1)
    closes = []
    market.subscribe(lambda m: closes.append(m.day) if m.day_complete else None,
                     busy=lambda: False)
    market.step_day(4)
    assert closes == [1, 2, 3, 4]


def test_bad_requests_are_refused():
    market = Market(seed=1, warmup_days=1)
    with pytest.raises(KeyError):
        market.price("NOPE")
    with pytest.raises(ValueError):
        market.bars("ORBX", "3d")
    assert len(market.bars("ORBX", "1d", count=0)) == 0
