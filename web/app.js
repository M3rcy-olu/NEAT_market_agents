/* Market Playground: the trading screen.

   The Python engine runs in worker.js.  This file asks it to move time
   forward, receives the new state, and draws it.  It never computes prices
   or fills itself. */

(() => {
  "use strict";

  const SAVE_KEY = "marketPlayground.save.v1";
  const UI_KEY = "marketPlayground.ui.v1";
  const FEE_PER_SHARE = 0.005;   // the broker's default commission
  const FEE_MIN = 1;
  const MINUS = "\u2212";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  // ------------------------------------------------------------ small helpers

  function h(tag, props, ...kids) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else node.setAttribute(key, value);
    }
    for (const kid of kids) if (kid != null) node.append(kid);
    return node;
  }

  function svg(tag, attrs) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
    return node;
  }

  function readJson(key) {
    try { return JSON.parse(localStorage.getItem(key) || "null"); } catch { return null; }
  }
  function writeJson(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage unavailable */ }
  }

  const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
  const usdCompact = new Intl.NumberFormat("en-US", {
    style: "currency", currency: "USD", notation: "compact", maximumFractionDigits: 1 });
  const whole = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
  const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });
  const px = (v) => v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const sign = (v) => (v > 0 ? "+" : v < 0 ? MINUS : "");
  const pct = (v, digits = 2) => sign(roundTo(v * 100, digits)) + Math.abs(v * 100).toFixed(digits) + "%";
  const signedUsd = (v) => sign(roundTo(v, 2)) + usd.format(Math.abs(v));
  const roundTo = (v, digits) => Math.round(v * 10 ** digits) / 10 ** digits;
  const tone = (v) => (v > 0 ? "up" : v < 0 ? "down" : "flat");
  const arrow = (v) => (v > 0 ? "▲ " : v < 0 ? "▼ " : "");
  const capital = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);

  function paint(node, value, text) {
    node.textContent = text;
    node.classList.remove("up", "down", "flat");
    node.classList.add(tone(value));
  }

  // Times from the engine are market-clock times stored as if they were UTC.
  const utc = { timeZone: "UTC" };
  const fDate = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric", ...utc });
  const fTime = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", ...utc });
  const fWhen = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", ...utc });
  const fDay = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", ...utc });
  const fShort = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", ...utc });
  const fWeekday = new Intl.DateTimeFormat("en-GB", { weekday: "short", ...utc });
  const fDayMonth = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", ...utc });
  const when = (t) => fWhen.format(new Date(t * 1000));
  const shortDay = (t) => fShort.format(new Date(t * 1000));

  function toast(text) {
    const node = h("div", { class: "toast", text });
    $("#toasts").append(node);
    setTimeout(() => node.remove(), 4500);
  }

  // ------------------------------------------------------------------- state

  const ui = Object.assign({ symbol: null, tf: "5m", speed: 5, sma: [], theme: null, list: "list", news: "news",
                             view: "trade" },
    readJson(UI_KEY) || {});
  const saveUi = () => writeJson(UI_KEY, ui);

  const S = {
    info: null, tickers: [], idx: {}, companies: {},
    clock: null, last: [], prev: [], account: null, focus: null, profile: null,
    positions: [], posSig: "", orders: [], fills: [], income: [], news: [], calendar: [], curve: [], stats: null, spark: [],
    symbol: null, tf: ui.tf, bars: [], marks: [], notes: new Map(), side: "buy",
    playing: false, speed: ui.speed, dirty: false, linesSig: "",
    bot: null, botFault: null, botLogKey: "",
  };
  const themeListeners = [];   // the Bots view redraws its own charts
  const viewListeners = [];
  const C = { chart: null, candle: null, volume: null, sma: {}, lines: [], fit: true, perf: null };
  const rows = new Map();     // symbol -> watchlist nodes
  const tiles = new Map();    // symbol -> heatmap tile nodes

  // ------------------------------------------------------- talking to Python

  let worker = null;
  let seq = 0;
  const waiting = new Map();

  function startWorker() {
    worker = new Worker("worker.js");
    worker.onmessage = ({ data }) => {
      if (data.type === "status") { setLoading(data.text); return; }
      const entry = waiting.get(data.id);
      if (!entry) return;
      waiting.delete(data.id);
      if (data.ok) entry.resolve(data.result);
      else entry.reject(new Error(data.error));
    };
    worker.onerror = (event) => {
      const error = new Error(event.message || "The market engine could not be loaded.");
      for (const entry of waiting.values()) entry.reject(error);
      waiting.clear();
    };
  }

  function rpc(cmd, args = {}) {
    return new Promise((resolve, reject) => {
      const id = ++seq;
      waiting.set(id, { resolve, reject });
      worker.postMessage({ id, cmd, args });
    });
  }

  // ----------------------------------------------------------------- loading

  function setLoading(text) { $("#loading-text").textContent = text; }
  function showLoading(text) {
    const box = $("#loading");
    box.classList.remove("failed");
    box.hidden = false;
    $("#loading-retry").hidden = true;
    setLoading(text);
  }
  function failLoading(error) {
    console.error(error);
    $("#loading").classList.add("failed");
    $("#loading").hidden = false;
    setLoading("Something went wrong while loading. Check your internet connection and try again.");
    $("#loading-hint").textContent = String(error.message || error).split("\n").slice(-2).join(" ").slice(0, 220);
    $("#loading-retry").hidden = false;
  }

  // ------------------------------------------------------------------ themes

  function colours() {
    const style = getComputedStyle(document.documentElement);
    const get = (name) => style.getPropertyValue(name).trim();
    return {
      surface: get("--surface"), text: get("--text"), text2: get("--text-2"),
      grid: get("--grid"), axis: get("--axis"), up: get("--up-mark"), down: get("--down-mark"),
      s1: get("--series-1"), s2: get("--series-2"), muted: get("--series-muted"), accent: get("--accent"),
    };
  }

  function fade(hex, alpha) {
    const n = parseInt(hex.slice(1), 16);
    return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
  }

  function isDark() {
    const forced = document.documentElement.dataset.theme;
    if (forced) return forced === "dark";
    return matchMedia("(prefers-color-scheme: dark)").matches;
  }

  // What every chart on the page shares: surface, text, grid and crosshair.
  function chartLook() {
    const c = colours();
    return {
      layout: { background: { type: "solid", color: c.surface }, textColor: c.text2,
                fontFamily: getComputedStyle(document.body).fontFamily, fontSize: 11,
                attributionLogo: false },   // credited in the page footer instead
      grid: { vertLines: { color: c.grid }, horzLines: { color: c.grid } },
      rightPriceScale: { borderColor: c.axis },
      timeScale: { borderColor: c.axis },
      crosshair: {
        vertLine: { color: c.axis, labelBackgroundColor: c.text2 },
        horzLine: { color: c.axis, labelBackgroundColor: c.text2 },
      },
    };
  }

  function applyTheme() {
    if (ui.theme) document.documentElement.dataset.theme = ui.theme;
    else delete document.documentElement.dataset.theme;
    for (const listener of themeListeners) listener();
    if (!C.chart) return;
    const c = colours();
    const base = chartLook();
    C.chart.applyOptions(base);
    C.candle.applyOptions({ upColor: c.up, downColor: c.down, wickUpColor: c.up, wickDownColor: c.down,
                            priceLineColor: c.text2 });
    C.sma[20].applyOptions({ color: c.s1 });
    C.sma[50].applyOptions({ color: c.s2 });
    if (S.bars.length) C.volume.setData(S.bars.map(volumeBar));
    drawMarks();
    S.linesSig = "";
    drawPriceLines();
    if (C.perf) {
      C.perf.chart.applyOptions(base);
      C.perf.you.applyOptions({ color: c.s1 });
      C.perf.index.applyOptions({ color: c.muted });
    }
  }

  // ------------------------------------------------------------- price chart

  function createChart() {
    const LC = window.LightweightCharts;
    C.chart = LC.createChart($("#chart"), {
      autoSize: true,
      rightPriceScale: { scaleMargins: { top: 0.08, bottom: 0.22 } },
      timeScale: { rightOffset: 4, timeVisible: true, secondsVisible: false },
      crosshair: { mode: LC.CrosshairMode.Normal },
    });
    C.candle = C.chart.addCandlestickSeries({ borderVisible: false });
    C.volume = C.chart.addHistogramSeries({
      priceScaleId: "volume", priceFormat: { type: "volume" },
      lastValueVisible: false, priceLineVisible: false,
    });
    // Volume lives in its own strip under the prices; the two never overlap.
    C.chart.priceScale("volume").applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
    for (const n of [20, 50]) {
      C.sma[n] = C.chart.addLineSeries({
        lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
      });
    }
    C.chart.subscribeCrosshairMove((param) => {
      const index = param && param.time ? barIndex(param.time) : -1;
      showReadout(index);
      showNote(index);
    });
  }

  function volumeBar(bar) {
    const c = colours();
    return { time: bar.time, value: bar.volume, color: fade(bar.close >= bar.open ? c.up : c.down, 0.45) };
  }

  function barIndex(time) {
    let lo = 0, hi = S.bars.length - 1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (S.bars[mid].time === time) return mid;
      if (S.bars[mid].time < time) lo = mid + 1; else hi = mid - 1;
    }
    return -1;
  }

  // The bar a moment belongs to: the last bar that starts at or before it.
  function barTimeFor(time) {
    let lo = 0, hi = S.bars.length - 1, found = null;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (S.bars[mid].time <= time) { found = S.bars[mid].time; lo = mid + 1; } else hi = mid - 1;
    }
    return found;
  }

  function smaSeries(n) {
    const out = [];
    let sum = 0;
    for (let i = 0; i < S.bars.length; i++) {
      sum += S.bars[i].close;
      if (i >= n) sum -= S.bars[i - n].close;
      if (i >= n - 1) out.push({ time: S.bars[i].time, value: sum / n });
    }
    return out;
  }

  function smaLast(n) {
    const count = S.bars.length;
    if (count < n) return null;
    let sum = 0;
    for (let i = count - n; i < count; i++) sum += S.bars[i].close;
    return { time: S.bars[count - 1].time, value: sum / n };
  }

  function drawAverages() {
    for (const n of [20, 50]) C.sma[n].setData(ui.sma.includes(n) ? smaSeries(n) : []);
  }

  function applyChart(payload) {
    if (!payload || payload.symbol !== S.symbol || payload.tf !== S.tf) return;
    const toBar = (i) => ({
      time: payload.t[i], open: payload.o[i], high: payload.h[i],
      low: payload.l[i], close: payload.c[i], volume: payload.v[i],
    });
    if (payload.reload) {
      S.bars = payload.t.map((_, i) => toBar(i));
      C.candle.setData(S.bars.map(({ time, open, high, low, close }) => ({ time, open, high, low, close })));
      C.volume.setData(S.bars.map(volumeBar));
      drawAverages();
      S.marks = [];
      for (const item of payload.news || []) S.marks.push(newsMark(item));
      for (const fill of payload.trades || []) S.marks.push({ time: fill.time, kind: fill.side });
      drawMarks();
      if (C.fit) {
        const count = S.bars.length;
        C.chart.timeScale().setVisibleLogicalRange({ from: count - 130, to: count + 4 });
        C.fit = false;
      } else {
        C.chart.timeScale().scrollToPosition(4, false);   // back to the newest bar
      }
    } else {
      for (let i = 0; i < payload.t.length; i++) {
        const bar = toBar(i);
        const last = S.bars[S.bars.length - 1];
        if (last && bar.time === last.time) S.bars[S.bars.length - 1] = bar;
        else if (!last || bar.time > last.time) S.bars.push(bar);
        else continue;
        C.candle.update({ time: bar.time, open: bar.open, high: bar.high, low: bar.low, close: bar.close });
        C.volume.update(volumeBar(bar));
        for (const n of ui.sma) {
          const point = smaLast(n);
          if (point) C.sma[n].update(point);
        }
      }
    }
    showReadout(-1);
  }

  const newsMark = (item) => ({
    time: item.time, text: item.text, up: item.up,
    kind: item.kind === "earnings" || item.kind === "dividend" ? item.kind : "news" });

  // Whether a piece of news belongs on the chart being shown: the company's
  // own news, its sector's, and market-wide news that was big enough to matter.
  function onChart(item) {
    if (item.symbol) return item.symbol === S.symbol;
    if (item.sector) return (S.companies[S.symbol] || {}).sector === item.sector;
    return item.mark;
  }

  function drawMarks() {
    if (!C.candle) return;
    const c = colours();
    const out = [];
    S.notes = new Map();     // bar time -> the news on that bar, for the pointer
    for (const mark of S.marks) {
      const time = barTimeFor(mark.time);
      if (time == null) continue;
      if (mark.kind === "news" || mark.kind === "earnings" || mark.kind === "dividend") {
        if (!S.notes.has(time)) S.notes.set(time, []);
        S.notes.get(time).push(mark);
      }
      if (mark.kind === "news") out.push({ time, position: "aboveBar", shape: "circle", color: c.text2, text: "N" });
      else if (mark.kind === "earnings") out.push({ time, position: "aboveBar", shape: "square", color: c.text2, text: "E" });
      else if (mark.kind === "dividend") out.push({ time, position: "aboveBar", shape: "circle", color: c.text2, text: "D" });
      else if (mark.kind === "buy") out.push({ time, position: "belowBar", shape: "arrowUp", color: c.up, text: "B" });
      else out.push({ time, position: "aboveBar", shape: "arrowDown", color: c.down, text: "S" });
    }
    out.sort((a, b) => a.time - b.time);
    C.candle.setMarkers(out);
  }

  // Which way a headline sent the price.  A dividend is neither good nor bad.
  const direction = (item) => (item.up == null ? h("b", { class: "muted", text: "$ " })
    : h("b", { class: item.up ? "up" : "down", text: item.up ? "▲ " : "▼ " }));

  // The headlines behind the N, E and D markers on the bar under the pointer.
  function showNote(index) {
    const node = $("#chart-note");
    const items = index >= 0 && S.bars[index] ? S.notes.get(S.bars[index].time) : null;
    if (!items) { node.hidden = true; return; }
    const lines = items.slice(-4).map((item) => h("span", null, direction(item), item.text));
    if (items.length > 4) lines.unshift(h("span", { class: "muted", text: `${items.length - 4} more before these` }));
    node.replaceChildren(...lines);
    node.hidden = false;
  }

  // Dashed lines for your average cost and any resting orders on this stock.
  function drawPriceLines() {
    if (!C.candle) return;
    const position = S.positions.find((p) => p.symbol === S.symbol);
    const resting = S.orders.filter((o) => o.status === "open" && o.symbol === S.symbol && o.type !== "market");
    const sig = JSON.stringify([S.symbol, position, resting.map((o) => [o.id, o.limit, o.stop])]);
    if (sig === S.linesSig) return;
    S.linesSig = sig;
    for (const line of C.lines) C.candle.removePriceLine(line);
    C.lines = [];
    const c = colours();
    const add = (price, color, title) => C.lines.push(C.candle.createPriceLine({
      price, color, title, lineWidth: 1, lineStyle: 2, axisLabelVisible: true }));
    if (position) add(position.avg_cost, c.accent, "Your cost");
    for (const o of resting) {
      add(o.type === "limit" ? o.limit : o.stop, o.side === "buy" ? c.up : c.down,
          `${capital(o.side)} ${o.qty} (${o.type})`);
    }
  }

  // The numbers for one bar: the one under the pointer, or else the latest.
  function showReadout(index) {
    const node = $("#readout");
    if (!(index >= 0)) index = S.bars.length - 1;
    const bar = S.bars[index];
    if (!bar) { node.textContent = ""; return; }
    const intraday = !["1d", "1w"].includes(S.tf);
    const stamp = intraday ? when(bar.time) : fDay.format(new Date(bar.time * 1000));
    const before = index > 0 ? S.bars[index - 1].close : bar.open;   // change since the bar before
    const change = before ? bar.close / before - 1 : 0;
    node.replaceChildren(
      h("span", { text: stamp }),
      part("Open", px(bar.open)), part("High", px(bar.high)), part("Low", px(bar.low)),
      part("Close", px(bar.close)),
      part("Change", arrow(change) + pct(change), tone(roundTo(change, 4))),
      part("Volume", compact.format(bar.volume)),
    );
  }
  function part(label, value, cls) {
    return h("span", null, label + " ", h("b", { class: cls || "", text: value }));
  }

  // ------------------------------------------------------------ applying state

  function applyState(st) {
    const full = Boolean(st.full);
    S.clock = st.clock;
    S.last = st.last;
    S.prev = st.prev;
    S.account = st.account;
    if (st.focus) S.focus = st.focus;

    const posSig = JSON.stringify(st.positions);
    const positionsChanged = posSig !== S.posSig;
    S.positions = st.positions;
    S.posSig = posSig;

    if (full) {
      S.fills = st.fills.slice();
      S.news = st.news.slice();
      S.curve = (st.curve || []).slice();
    } else {
      S.fills.push(...st.fills);
      S.news.push(...st.news);
      if (st.curve) S.curve.push(...st.curve);
    }
    if (S.news.length > 60) S.news.splice(0, S.news.length - 60);
    if (S.fills.length > 400) S.fills.splice(0, S.fills.length - 400);

    const ordersChanged = Boolean(st.orders);
    if (st.orders) {
      if (!full) announceOrderChanges(S.orders, st.orders);
      S.orders = st.orders;
    }
    if (st.income) {
      // A dividend landing in the account is worth saying out loud.
      const paid = st.income.filter((item) => item.kind === "dividend");
      const before = S.income.filter((item) => item.kind === "dividend").length;
      if (!full && paid.length > before) {
        const fresh = paid.slice(before - paid.length);
        const total = fresh.reduce((sum, item) => sum + item.amount, 0);
        toast(fresh.length === 1
          ? `Dividend: ${usd.format(total)} from ${fresh[0].symbol} (${whole.format(fresh[0].qty)} × ${usd.format(fresh[0].per_share)})`
          : `Dividends: ${usd.format(total)} from ${fresh.map((item) => item.symbol).join(", ")}`);
      }
      S.income = st.income;
    }
    if (st.stats) S.stats = st.stats;
    if (st.spark) { S.spark = st.spark; drawSparks(); }
    if (st.profile && st.profile.symbol === S.symbol) S.profile = st.profile;
    if (st.calendar) { S.calendar = st.calendar; renderCalendar(); }
    if (st.bot !== undefined) applyBot(st.bot, full);

    renderClock();
    renderAccount();
    renderLists();
    renderSymbolHead();
    renderAbout();
    if (!$("#tab-company").hidden) renderCompany();
    renderPositions();
    renderTicket();
    if (ordersChanged) renderOrders();
    if (full || st.fills.length || st.income) renderHistory();
    if (full || st.news.length) renderNews(full ? 0 : st.news.length);
    if (full || st.curve || !$("#tab-performance").hidden) renderPerformance();

    if (st.chart) applyChart(st.chart);
    if (!full) {
      const reloaded = st.chart && st.chart.reload;
      let added = false;
      if (!reloaded) {
        for (const item of st.news) {
          if (onChart(item)) { S.marks.push(newsMark(item)); added = true; }
        }
        for (const fill of st.fills) {
          if (fill.symbol === S.symbol) { S.marks.push({ time: fill.time, kind: fill.side }); added = true; }
        }
        if (added) drawMarks();
      }
      // Big news about a stock you own is worth an interruption.
      if (st.news.length <= 3) {
        for (const item of st.news) {
          if (item.symbol && (item.big || item.kind === "earnings") && S.positions.some((p) => p.symbol === item.symbol)) {
            toast(`${item.up ? "▲" : "▼"} ${item.text}`);
          }
        }
      }
      // A bot can fill a dozen orders in one go: say so once.
      if (st.fills.length > 3) toast(`${st.fills.length} orders were filled. They are listed under Activity.`);
      for (const fill of st.fills) {
        const text = `${fill.side === "buy" ? "Bought" : "Sold"} ${whole.format(fill.qty)} ${fill.symbol} at ${usd.format(fill.price)}`;
        if (st.fills.length <= 3) toast(text);
        if (fill.order === S.ticketOrder) { ticketMessage("ok", `Filled: ${text.toLowerCase()}.`.replace(fill.symbol.toLowerCase(), fill.symbol)); S.ticketOrder = null; }
      }
    }
    if (positionsChanged || ordersChanged) drawPriceLines();
    S.dirty = true;
  }

  function announceOrderChanges(before, after) {
    const was = new Map(before.map((o) => [o.id, o.status]));
    for (const o of after) {
      if (was.get(o.id) !== "open") continue;
      const what = `${capital(o.side)} ${whole.format(o.qty)} ${o.symbol}`;
      if (o.status === "expired") toast(`${what}: the order expired at the close without filling`);
      if (o.status === "rejected") toast(`${what} was rejected: ${o.reason}`);
    }
  }

  // ------------------------------------------------------------------ top bar

  function renderClock() {
    const { time, open } = S.clock;
    const now = new Date(time * 1000);
    $("#clock-date").textContent = fDate.format(now);
    $("#clock-time").textContent = fTime.format(now);
    const pill = $("#clock-status");
    // The short wording is shown where the top bar is short of room.
    pill.replaceChildren(h("span", { class: "roomy", text: open ? "Market open" : "Market closed" }),
      h("span", { class: "tight", text: open ? "Open" : "Closed" }));
    pill.classList.toggle("open", open);
    $("#to-close").disabled = !open;
  }

  function renderAccount() {
    const a = S.account;
    $("#acct-equity").textContent = usd.format(a.equity);
    $("#acct-cash").textContent = usd.format(a.cash);
    const rate = (a.rate * 100).toFixed(2) + "%";
    $("#acct-rate").textContent = a.rate > 0 ? `earns ${rate}` : "";
    $("#acct-cash").parentNode.title = a.rate > 0
      ? `Cash you are not using earns interest: ${rate} a year, the central bank's rate, added after each close. So far: ${usd.format(a.interest)}.`
      : "";
    const change = a.equity - a.day_base;
    const share = a.day_base ? change / a.day_base : 0;
    paint($("#acct-day"), roundTo(change, 2), `${arrow(roundTo(change, 2))}${signedUsd(change)} (${pct(share)})`);
  }

  function renderPlay() {
    $("#play").setAttribute("aria-pressed", String(S.playing));
    $("#play-label").textContent = S.playing ? "Pause" : "Play";
    $("#play-icon").setAttribute("d", S.playing ? "M3.5 2.5h3.2v11H3.5zM9.3 2.5h3.2v11H9.3z" : "M4 2.5v11l9-5.5z");
    for (const button of $$("#speed button")) {
      button.setAttribute("aria-pressed", String(Number(button.dataset.speed) === S.speed));
    }
  }

  // -------------------------------------------------------- watchlist, heatmap

  function buildLists() {
    const list = $("#watchlist");
    list.replaceChildren();
    rows.clear();
    for (const symbol of [S.info.index, ...S.tickers]) {
      const isIndex = symbol === S.info.index;
      const last = h("span", { class: "wl-last" });
      const chg = h("span", { class: "wl-chg" });
      const badge = h("span", { class: "wl-badge", hidden: "" });
      const line = svg("polyline", {});
      const spark = svg("svg", { class: "wl-spark", viewBox: "0 0 56 22", "aria-hidden": "true" });
      spark.append(line);
      const row = h("button", { type: "button", class: "wl-row" + (isIndex ? " is-index" : "") },
        h("span", { class: "wl-id" },
          h("span", { class: "wl-ticker" }, h("span", { text: isIndex ? "Market index" : symbol }), badge),
          h("span", { class: "wl-name", text: isIndex ? "Average of all 15" : S.companies[symbol].name })),
        spark,
        h("span", { class: "wl-px" }, last, chg));
      row.addEventListener("click", () => selectSymbol(symbol));
      list.append(row);
      if (isIndex) list.append(h("div", { class: "wl-divider" }));
      rows.set(symbol, { row, last, chg, line, badge });
    }

    const heat = $("#heatmap");
    heat.replaceChildren();
    tiles.clear();
    const sectors = new Map();
    for (const ticker of S.tickers) {
      const sector = S.companies[ticker].sector;
      if (!sectors.has(sector)) sectors.set(sector, []);
      sectors.get(sector).push(ticker);
    }
    for (const [sector, members] of sectors) {
      const grid = h("div", { class: "heat-tiles" });
      for (const ticker of members) {
        const value = h("span");
        const tile = h("button", { type: "button", class: "heat-tile", title: S.companies[ticker].name },
          h("b", { text: ticker }), value);
        tile.addEventListener("click", () => selectSymbol(ticker));
        grid.append(tile);
        tiles.set(ticker, { tile, value });
      }
      heat.append(h("div", { class: "heat-sector" }, h("span", { class: "label", text: sector }), grid));
    }
    heat.append(h("div", { class: "heat-scale" },
      h("span", { text: `${MINUS}3% today` }), h("i"), h("span", { text: "+3% today" })));
  }

  function dayChange(symbol) {
    const i = S.idx[symbol];
    return S.prev[i] ? S.last[i] / S.prev[i] - 1 : 0;
  }

  function renderLists() {
    for (const [symbol, nodes] of rows) {
      const change = dayChange(symbol);
      nodes.last.textContent = px(S.last[S.idx[symbol]]);
      paint(nodes.chg, roundTo(change, 4), arrow(roundTo(change, 4)) + pct(change));
      nodes.row.setAttribute("aria-current", String(symbol === S.symbol));
    }
    for (const [symbol, nodes] of tiles) {
      const change = roundTo(dayChange(symbol), 4);
      nodes.value.textContent = arrow(change) + pct(change);
      const strength = Math.min(Math.abs(change) / 0.03, 1);
      nodes.tile.style.background = change === 0 ? "" :
        `color-mix(in srgb, var(${change > 0 ? "--up-mark" : "--down-mark"}) ${Math.round(12 + 50 * strength)}%, var(--surface-2))`;
      nodes.tile.setAttribute("aria-current", String(symbol === S.symbol));
    }
  }

  function drawSparks() {
    for (const [symbol, nodes] of rows) {
      const series = S.spark[S.idx[symbol]] || [];
      if (series.length < 2) continue;
      const lo = Math.min(...series), hi = Math.max(...series);
      const span = hi - lo || 1;
      nodes.line.setAttribute("points", series.map((v, i) =>
        `${(2 + (52 * i) / (series.length - 1)).toFixed(1)},${(20 - (18 * (v - lo)) / span).toFixed(1)}`).join(" "));
    }
  }

  // ------------------------------------------------------- chart header, about

  function renderSymbolHead() {
    if (!S.symbol) return;
    const isIndex = S.symbol === S.info.index;
    const i = S.idx[S.symbol];
    const company = S.companies[S.symbol];
    $("#sym-ticker").textContent = isIndex ? "Market index" : S.symbol;
    $("#sym-name").textContent = isIndex ? "The average of all 15 stocks" : company.name;
    const chip = $("#sym-sector");
    chip.hidden = isIndex;
    if (!isIndex) chip.textContent = company.sector;
    $("#sym-price").textContent = px(S.last[i]);
    const diff = S.last[i] - S.prev[i];
    const change = dayChange(S.symbol);
    paint($("#sym-change"), roundTo(diff, 2),
      `${arrow(roundTo(diff, 2))}${sign(roundTo(diff, 2))}${px(Math.abs(diff))} (${pct(change)}) today`);
    const f = S.focus && S.focus.symbol === S.symbol ? S.focus : null;
    $("#sym-quote").textContent = f && f.bid ? `Sell at ${px(f.bid)} · Buy at ${px(f.ask)}` : "";
  }

  const factRow = (label, value, tip, cls) => h("div", tip ? { title: tip } : null,
    h("dt", { text: label }), h("dd", { class: cls || "", text: value }));
  const PE_LABEL = "Price ÷ yearly profit (P/E)";
  const PE_TIP = "What you pay for each $1 the company earns in a year. A high number means investors expect its profits to grow.";
  const peText = (price, eps) => (eps > 0 ? (price / eps).toFixed(1) : "No profit to compare");
  const DIVIDEND_TIP = "Cash the company pays its shareholders out of its profit, four times a year. The percentage is a year of dividends compared with today's share price.";
  const dividendText = (d, price) => (d && d.yearly > 0
    ? `${usd.format(d.yearly)} a year (${(d.yearly / price * 100).toFixed(1)}%)` : "Pays none");

  function renderAbout() {
    const box = $("#about");
    const p = S.profile && S.profile.symbol === S.symbol ? S.profile : null;
    const f = S.focus && S.focus.symbol === S.symbol ? S.focus : null;
    if (!p || !f) { box.replaceChildren(); $("#about-blurb").textContent = ""; return; }
    const isIndex = S.symbol === S.info.index;
    $("#about-title").textContent = "About " + (isIndex ? "the market index" : p.name);
    $("#about-blurb").textContent = isIndex
      ? "The average of all the stocks here. It shows how the market as a whole is doing, and it is the yardstick your own results are measured against."
      : p.about || "";
    const price = S.last[S.idx[S.symbol]];
    const items = [];
    if (!isIndex) {
      items.push(factRow("Sector", p.sector));
      if (f.market_cap) items.push(factRow("Company value", usdCompact.format(f.market_cap)));
      items.push(factRow(PE_LABEL, peText(price, p.eps), PE_TIP));
      items.push(factRow("Dividend", dividendText(p.dividend, price), DIVIDEND_TIP));
      items.push(factRow("Next earnings report",
        p.next_report.days === 1 ? "Next trading day" : shortDay(p.next_report.time),
        "The day the company next tells investors how much profit it made. The share price often jumps that morning."));
    }

    const low = Math.min(p.low52, f.low), high = Math.max(p.high52, f.high);
    const at = Math.min(Math.max((price - low) / (high - low || 1), 0), 1);
    const marker = h("i");
    marker.style.left = (at * 100).toFixed(1) + "%";
    items.push(h("div", { class: "range" },
      h("div", { class: "range-top" }, h("dt", { text: "Past year's range" }),
        h("dd", { text: `${Math.round(at * 100)}% of the way up` })),
      h("div", { class: "range-bar" }, marker),
      h("div", { class: "range-ends" }, h("span", { text: px(low) }), h("span", { text: px(high) }))));
    box.replaceChildren(...items);
  }

  function nextDividendRow(d) {
    const next = d && d.next;
    if (!next) {
      return factRow("Next dividend", "None", "This company keeps all of its profit to grow the business, so the only return is the share price.");
    }
    const amount = (next.declared ? "" : "About ") + usd.format(next.amount);
    const text = next.days === 1 && S.clock && !S.clock.open
      ? `${amount} a share tomorrow, to shares already held`
      : `${amount} a share on ${shortDay(next.time)} · own it by the close on ${shortDay(next.hold_by)}`;
    return factRow("Next dividend", text,
      "It is paid before the market opens, to whoever held the shares at the close of the day before. The share price opens lower by about the same amount, so buying just for the dividend gains nothing."
      + (next.declared ? "" : " The amount is set in the earnings report before it."));
  }

  // The Company tab: how the stock trades, its profits, and its past reports.
  function renderCompany() {
    const p = S.profile && S.profile.symbol === S.symbol ? S.profile : null;
    const f = S.focus && S.focus.symbol === S.symbol ? S.focus : null;
    if (!p || !f) return;
    const isIndex = S.symbol === S.info.index;
    const price = S.last[S.idx[S.symbol]];
    $("#tab-company").classList.toggle("is-index", isIndex);
    $("#company-profits-box").hidden = isIndex;
    $("#company-reports-box").hidden = isIndex;

    const trading = [factRow("Today's range", `${px(f.low)} to ${px(f.high)}`)];
    trading.push(factRow("Past year's range",
      `${px(Math.min(p.low52, f.low))} to ${px(Math.max(p.high52, f.high))}`));
    if (p.typical_day_move) {
      trading.push(factRow("Typical daily move", "±" + (p.typical_day_move * 100).toFixed(1) + "%",
        "The average size of its daily rise or fall over the last three months."));
    }
    if (!isIndex) {
      trading.push(factRow("Shares traded today", compact.format(f.volume)));
      trading.push(factRow("Usual shares per day", compact.format(p.avg_volume)));
      const leaning = p.beta > 1.2 ? "Strongly" : p.beta < 0.7 ? "Weakly" : "About average";
      trading.push(factRow("Follows the market", `${leaning} (${p.beta.toFixed(2)}×)`,
        "When the market index moves 1%, this stock tends to move by about this many percent."));
    }
    $("#company-trading").replaceChildren(...trading);
    if (isIndex) return;

    const days = p.next_report.days;
    const growth = p.eps_growth == null ? null : roundTo(p.eps_growth, 3);
    const last = p.reports[0];
    const beat = last ? roundTo(last.surprise, 3) : 0;
    $("#company-profits").replaceChildren(
      factRow("Profit per share, past year", usd.format(p.eps),
        "The company's profit over its last four quarters, divided by its number of shares."),
      factRow(PE_LABEL, peText(price, p.eps), PE_TIP),
      factRow("Profit growth, past year", growth == null ? "No comparison" : arrow(growth) + pct(growth, 1),
        "Profit over the last four quarters compared with the four before.", growth == null ? "" : tone(growth)),
      factRow("Next report",
        `${shortDay(p.next_report.time)} · ${days === 1 ? "next trading day" : `in ${days} trading days`}`,
        "The day the company next tells investors how much profit it made. The share price often jumps that morning."),
      factRow("Dividend per share", dividendText(p.dividend, price), DIVIDEND_TIP),
      nextDividendRow(p.dividend),
      factRow("Last report", !last ? "None yet"
        : beat > 0 ? `Beat forecasts by ${pct(last.surprise, 1).slice(1)}`
        : beat < 0 ? `Missed forecasts by ${pct(last.surprise, 1).slice(1)}` : "In line with forecasts",
        "", last ? tone(beat) : ""));

    const body = $("#rows-reports");
    if (!p.reports.length) {
      body.replaceChildren(h("tr", { class: "empty" }, h("td", { colspan: 5, text: "No reports yet." })));
      return;
    }
    body.replaceChildren(...p.reports.map((r) => {
      const surprise = roundTo(r.surprise, 3);
      const cell = (value, text, sub) => {
        const node = h("td", { class: "num" });
        if (value != null) node.append(h("span", { class: tone(value), text }));
        if (sub) node.append(h("span", { class: "sub", text: sub }));
        return node;
      };
      const move = r.open_move == null ? null : roundTo(r.open_move, 3);
      return h("tr", null,
        h("td", null, h("b", { text: r.quarter }),
          h("span", { class: "sub", text: fDay.format(new Date(r.time * 1000)) })),
        h("td", { class: "num", text: usd.format(r.eps) }),
        h("td", { class: "num", text: usd.format(r.estimate) }),
        cell(surprise, arrow(surprise) + pct(r.surprise, 1),
          r.outlook > 0 ? "Forecast raised" : r.outlook < 0 ? "Forecast cut" : ""),
        cell(move, move == null ? "" : arrow(move) + pct(r.open_move, 1)));
    }));
  }

  // ------------------------------------------------------------------- tables

  function syncRows(body, items, keyOf, create, update, emptyText, columns) {
    if (!items.length) {
      body.replaceChildren(h("tr", { class: "empty" }, h("td", { colspan: columns, text: emptyText })));
      return;
    }
    const existing = new Map();
    for (const row of Array.from(body.children)) {
      if (row.dataset.key) existing.set(row.dataset.key, row); else row.remove();
    }
    let previous = null;
    for (const item of items) {
      const key = String(keyOf(item));
      let row = existing.get(key);
      if (row) existing.delete(key);
      else { row = create(item); row.dataset.key = key; }
      update(row, item);
      const wanted = previous ? previous.nextSibling : body.firstChild;
      if (wanted !== row) body.insertBefore(row, wanted);
      previous = row;
    }
    for (const row of existing.values()) row.remove();
  }

  function renderPositions() {
    $("#count-positions").textContent = S.positions.length ? String(S.positions.length) : "";
    syncRows($("#rows-positions"), S.positions, (p) => p.symbol,
      (p) => {
        const sell = h("button", { type: "button", class: "btn-link", text: "Sell" });
        sell.addEventListener("click", (event) => {
          event.stopPropagation();
          const held = S.positions.find((x) => x.symbol === p.symbol);
          selectSymbol(p.symbol).then(() => {
            setSide("sell");
            $("#qty").value = held ? held.qty : 1;
            renderTicket();
            $("#qty").focus();
          });
        });
        const row = h("tr", { class: "clickable" },
          h("td", null, h("b", { text: p.symbol })),
          h("td", { class: "num" }), h("td", { class: "num" }), h("td", { class: "num" }),
          h("td", { class: "num" }), h("td", { class: "num" }), h("td", { class: "num" }, sell));
        row.addEventListener("click", () => selectSymbol(p.symbol));
        return row;
      },
      (row, p) => {
        const price = S.last[S.idx[p.symbol]];
        const gain = roundTo(p.qty * (price - p.avg_cost), 2);
        const cells = row.children;
        cells[1].textContent = whole.format(p.qty);
        cells[2].textContent = px(p.avg_cost);
        cells[3].textContent = px(price);
        cells[4].textContent = usd.format(p.qty * price);
        paint(cells[5], gain, `${arrow(gain)}${signedUsd(gain)} (${pct(price / p.avg_cost - 1)})`);
        cells[5].classList.add("num");
      },
      "You don't own any shares yet. Pick a stock on the left and place a buy order.", 7);
  }

  function renderOrders() {
    const open = S.orders.filter((o) => o.status === "open");
    $("#count-orders").textContent = open.length ? String(open.length) : "";
    const body = $("#rows-orders");
    if (!S.orders.length) {
      body.replaceChildren(h("tr", { class: "empty" },
        h("td", { colspan: 6, text: "No orders yet. Orders you place appear here until they fill." })));
      return;
    }
    const sorted = S.orders.slice().sort((a, b) => (a.status === "open" ? 0 : 1) - (b.status === "open" ? 0 : 1) || b.id - a.id);
    body.replaceChildren(...sorted.map((o) => {
      const priceText = o.type === "limit" ? `${px(o.limit)} or better`
        : o.type === "stop" ? `Triggers at ${px(o.stop)}` : "Market";
      const status = h("td", { class: "wrap" });
      if (o.status === "filled") status.textContent = `Filled at ${px(o.fill_price)}`;
      else if (o.status === "rejected") {
        status.textContent = "Rejected: " + String(o.reason || "not accepted").split(":")[0];
        status.title = capital(o.reason || "");
      } else if (o.status === "open") {
        status.textContent = o.type === "market" ? "Open"
          : o.tif === "day" ? "Open, today only" : "Open until cancelled";
      } else status.textContent = capital(o.status);
      const action = h("td", { class: "num" });
      if (o.status === "open") {
        const cancel = h("button", { type: "button", class: "btn-link", text: "Cancel" });
        cancel.addEventListener("click", () => cancelOrder(o.id));
        action.append(cancel);
      }
      return h("tr", null,
        h("td", { text: when(o.time) }),
        h("td", null, h("span", { class: "side-" + o.side, text: capital(o.side) }), ` ${o.symbol}`),
        h("td", { class: "num", text: whole.format(o.qty) }),
        h("td", { class: "num", text: priceText }),
        status,
        action);
    }));
  }

  const fMonth = new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric", ...utc });

  // Everything that changed the account: filled orders, dividends, interest.
  function renderHistory() {
    const body = $("#rows-history");
    const items = S.fills.slice(-200).map((f) => ({ time: f.time, fill: f }))
      .concat(S.income.map((item) => ({ time: item.time, income: item })));
    if (!items.length) {
      body.replaceChildren(h("tr", { class: "empty" },
        h("td", { colspan: 6, text: "Nothing yet. Filled orders, dividends and interest on your cash are listed here." })));
      return;
    }
    items.sort((x, y) => y.time - x.time);
    const gain = (value) => {
      const cell = h("td", { class: "num" });
      paint(cell, roundTo(value, 2), arrow(roundTo(value, 2)) + signedUsd(value));
      cell.classList.add("num");
      return cell;
    };
    body.replaceChildren(...items.slice(0, 220).map(({ fill: f, income }) => {
      if (income && income.kind === "dividend") {
        return h("tr", null,
          h("td", { text: fDayMonth.format(new Date(income.time * 1000)) + ", before the open" }),
          h("td", null, h("span", { class: "side-income", text: "Dividend" }), ` ${income.symbol}`),
          h("td", { class: "num", text: whole.format(income.qty) }),
          h("td", { class: "num", text: px(income.per_share) }),
          h("td", { class: "num", text: "" }),
          gain(income.amount));
      }
      if (income) {
        const [year, month] = income.month.split("-").map(Number);
        const running = S.clock && fMonth.format(new Date(S.clock.time * 1000)) === fMonth.format(new Date(Date.UTC(year, month - 1, 1)));
        return h("tr", null,
          h("td", { text: fMonth.format(new Date(Date.UTC(year, month - 1, 1))) + (running ? ", so far" : "") }),
          h("td", null, h("span", { class: "side-income", text: "Interest" }), " on your cash"),
          h("td", { class: "num", text: "" }), h("td", { class: "num", text: "" }), h("td", { class: "num", text: "" }),
          gain(income.amount));
      }
      return h("tr", null,
        h("td", { text: when(f.time) }),
        h("td", null, h("span", { class: "side-" + f.side, text: f.side === "buy" ? "Bought" : "Sold" }), ` ${f.symbol}`),
        h("td", { class: "num", text: whole.format(f.qty) }),
        h("td", { class: "num", text: px(f.price) }),
        h("td", { class: "num", text: usd.format(f.commission) }),
        f.side === "sell" ? gain(f.pnl) : h("td", { class: "num", text: "" }));
    }));
  }

  const symbolButton = (symbol) => Object.assign(
    h("button", { type: "button", class: "btn-link", text: symbol }), { onclick: () => selectSymbol(symbol) });

  function renderNews(freshCount) {
    const list = $("#news");
    if (!S.news.length) {
      list.replaceChildren(h("li", { class: "empty", text: "Nothing yet. News that moves prices shows up here." }));
      return;
    }
    const recent = S.news.slice(-25).reverse();
    list.replaceChildren(...recent.map((item, i) => {
      const who = item.symbol ? symbolButton(item.symbol)
        : h("span", { text: item.sector || "Whole market" });
      const stamp = item.early ? fDayMonth.format(new Date(item.time * 1000)) + ", before the open" : when(item.time);
      return h("li", { class: i < freshCount ? "fresh" : "" },
        h("span", { class: "news-meta" }, h("span", { text: stamp }), "·", who),
        h("span", { class: "news-text" }, direction(item), item.text),
        item.note ? h("span", { class: "news-note", text: item.note }) : null);
    }));
  }

  // What is scheduled: earnings reports and economic announcements.  Only
  // the dates are known in advance, never the results.
  function renderCalendar() {
    const soon = new Map();
    for (const item of S.calendar) {
      if (item.kind === "earnings" && item.days <= 5 && !soon.has(item.symbol)) soon.set(item.symbol, item);
    }
    for (const [symbol, nodes] of rows) {
      const item = soon.get(symbol);
      nodes.badge.hidden = !item;
      if (!item) continue;
      nodes.badge.textContent = "E · " + (item.days === 0 ? "today" : fWeekday.format(new Date(item.time * 1000)));
      nodes.badge.title = `Reports earnings on ${shortDay(item.time)}, before the market opens`;
    }

    const list = $("#calendar");
    if (!S.calendar.length) {
      list.replaceChildren(h("li", { class: "empty", text: "Nothing is scheduled for the next few weeks." }));
      return;
    }
    const groups = [];
    for (const item of S.calendar) {
      const last = groups[groups.length - 1];
      if (last && last.days === item.days) last.items.push(item);
      else groups.push({ days: item.days, time: item.time, items: [item] });
    }
    list.replaceChildren(...groups.slice(0, 12).map((group) => {
      const date = shortDay(group.time);
      const label = group.days === 0 ? `Today, ${date}` : group.days === 1 ? `${date} · next trading day` : date;
      return h("li", null, h("span", { class: "cal-date", text: label }),
        h("ul", { class: "cal-items" }, ...group.items.map((item) => {
          const what = h("span");
          if (item.symbol) {
            what.append(symbolButton(item.symbol),
              " " + item.title.replace(S.companies[item.symbol].name, "").trim());
          } else what.textContent = item.title;
          if (item.kind === "dividend") {
            what.append(h("span", { class: "news-note",
              text: item.days === 0 ? "Paid this morning." : `Goes to shares held at the close on ${shortDay(item.hold_by)}.` }));
          }
          return h("li", null,
            h("span", { class: "cal-when", text: item.early ? "Before open" : fTime.format(new Date(item.time * 1000)) }),
            what);
        })));
    }));
  }

  function setNewsMode(mode) {
    ui.news = mode === "calendar" ? "calendar" : "news";
    $("#news").hidden = ui.news !== "news";
    $("#calendar").hidden = ui.news === "news";
    $("#news-title").textContent = ui.news === "news" ? "News" : "Coming up";
    for (const button of $$("#news-mode button")) {
      button.setAttribute("aria-pressed", String(button.dataset.mode === ui.news));
    }
  }

  function openTab(name) {
    for (const tab of $$("#tabs button")) {
      tab.setAttribute("aria-selected", String(tab.dataset.tab === name));
      $("#tab-" + tab.dataset.tab).hidden = tab.dataset.tab !== name;
    }
    if (name === "performance") renderPerformance();
    if (name === "company") renderCompany();
    if (name === "bot") { fillBotPick(); S.botLogKey = ""; renderBot(); }
  }

  // ---------------------------------------------------- a bot in this game

  const BAR_WORDS = { "1m": "every minute", "5m": "every 5 minutes", "15m": "every 15 minutes",
                      "30m": "every 30 minutes", "1h": "every hour", "1d": "at each close" };
  const faultText = (fault) => (fault.line ? `Line ${fault.line}: ` : "") + fault.message;

  // Lines of a bot's output.  `lines` are {time, text}, oldest first.
  function renderLog(list, lines, emptyText, newestFirst) {
    if (!lines.length) {
      list.replaceChildren(h("li", { class: "note", text: emptyText }));
      return;
    }
    const nodes = lines.map((line) => h("li", { class: line.bad ? "bad" : "" },
      h("time", { text: when(line.time) }), h("span", { text: line.text })));
    if (newestFirst) nodes.reverse();
    list.replaceChildren(...nodes);
  }

  function applyBot(bot, full) {
    const was = S.bot;
    if (!bot) { S.bot = null; renderBot(); return; }
    const same = Boolean(was) && was.id === bot.id;
    const lines = same && !full ? was.lines : [];
    lines.push(...bot.log);
    if (lines.length > 300) lines.splice(0, lines.length - 300);
    S.bot = { ...bot, lines };
    if (same && was.running && !bot.running && bot.error) {
      toast(`Your bot stopped. ${faultText(bot.error)}`);
    }
    renderBot();
  }

  function renderBot() {
    const bot = S.bot;
    const running = Boolean(bot && bot.running);
    $("#count-bot").textContent = running ? "on" : "";
    if ($("#tab-bot").hidden) return;
    const count = (n, word) => `${whole.format(n)} ${word}${n === 1 ? "" : "s"}`;
    let title = "No bot is running";
    let detail = "Pick a bot and it will trade in this game next to you. It shares your account: your cash and your shares.";
    if (running) {
      title = `${bot.name} is trading`;
      detail = `It looks at the market ${BAR_WORDS[bot.bar]}. ${capital(count(bot.bars, "look"))} so far, ${count(bot.orders, "order")} placed.`;
    } else if (bot) {
      title = `${bot.name} has stopped`;
      detail = bot.error ? "It hit a mistake in its code. Your game carries on without it."
        : `It looked at the market ${count(bot.bars, "time")} and placed ${count(bot.orders, "order")}. What it bought is still yours.`;
    }
    $("#bot-title").textContent = title;
    $("#bot-detail").textContent = detail;
    const toggle = $("#bot-toggle");
    toggle.textContent = running ? "Stop bot" : "Start bot";
    toggle.classList.toggle("btn-primary", !running);
    $("#bot-pick").disabled = running;
    const fault = (bot && bot.error) || S.botFault;
    $("#bot-error").hidden = !fault;
    if (fault) $("#bot-error").textContent = faultText(fault) + (fault.code ? `  (${fault.code})` : "");
    const lines = bot ? bot.lines : [];
    const key = bot ? `${bot.id}:${lines.length}:${lines.length ? lines[lines.length - 1].time : 0}` : "";
    if (key !== S.botLogKey || !key) {
      S.botLogKey = key;
      renderLog($("#bot-log"), lines, bot
        ? "Nothing printed yet. What the bot writes with ctx.log(...) or print(...) appears here, newest first."
        : "A bot is a short Python script. Write one, or try an example, under Bots at the top of the page.", true);
    }
  }

  // The list of bots to choose from comes from the Bots view (bots.js).
  function fillBotPick(prefer) {
    const pick = $("#bot-pick");
    const scripts = Playground.scripts ? Playground.scripts.list() : [];
    const chosen = prefer || pick.value || (Playground.scripts && Playground.scripts.current());
    pick.replaceChildren();
    for (const group of ["My bots", "Examples"]) {
      const items = scripts.filter((script) => script.group === group);
      if (!items.length) continue;
      const box = h("optgroup", { label: group });
      for (const script of items) box.append(h("option", { value: script.id, text: script.name }));
      pick.append(box);
    }
    if (scripts.some((script) => script.id === chosen)) pick.value = chosen;
    $("#bot-toggle").disabled = !scripts.length;
  }

  async function botCommand(command, args) {
    while (busy) await new Promise((resolve) => setTimeout(resolve, 20));
    busy = true;
    try {
      const result = await rpc(command, args);
      S.botFault = result.ok ? null : result.error;
      if (result.state) applyState(result.state);
      renderBot();
      saveGame();
      return result;
    } finally {
      busy = false;
    }
  }
  const startBot = (source, name) => botCommand("bot_start", { source, name });
  const stopBot = () => botCommand("bot_stop", {});

  // ------------------------------------------------------- Trade and Bots

  function setView(view) {
    ui.view = view === "bots" ? "bots" : "trade";
    saveUi();
    if (ui.view !== "trade" && S.playing) { S.playing = false; renderPlay(); saveGame(); }
    $("#app").dataset.view = ui.view;
    $("#view-trade").hidden = ui.view !== "trade";
    $("#view-bots").hidden = ui.view !== "bots";
    for (const button of $$("#view button")) {
      button.setAttribute("aria-pressed", String(button.dataset.view === ui.view));
    }
    for (const listener of viewListeners) listener(ui.view);
    if (ui.view === "trade" && S.info && !$("#tab-performance").hidden) renderPerformance();
  }

  // -------------------------------------------------------------- performance

  function renderPerformance() {
    renderTiles();
    drawPerformanceChart();
  }

  // Returns are worked out from the live account, so they match the top bar.
  function renderTiles() {
    const s = S.stats;
    if (!s || !S.account) return;
    const mine = S.account.equity / S.account.start_cash - 1;
    const market = S.last[S.idx[S.info.index]] / S.account.index_start - 1;
    const tile = (label, text, value, explain) => {
      const node = h("span", { class: "tile-value", text });
      if (value != null) node.classList.add(tone(value));
      return h("div", { class: "tile", title: explain || "" }, h("span", { class: "label", text: label }), node);
    };
    const r = (v) => roundTo(v, 4);
    $("#tiles").replaceChildren(
      tile("Your return", arrow(r(mine)) + pct(mine), r(mine),
        "How much your account has grown or shrunk since you started."),
      tile("Market index", arrow(r(market)) + pct(market), r(market),
        "What you would have made by simply owning every stock equally and keeping the dividends."),
      tile("You vs the market", arrow(r(mine - market)) + pct(mine - market), r(mine - market),
        "Your return minus the market index's. Above zero means you beat the market."),
      tile("Worst drop", pct(s.max_drawdown), null,
        "The biggest fall in your account value from a high point to a later low."),
      tile("Sharpe ratio", s.periods >= 20 ? s.sharpe.toFixed(2) : "After 20 days", null,
        "Return earned for the risk taken. Above 1 is good; below 0 means you lost money."),
      tile("Profitable sales", s.sells ? `${Math.round(s.win_rate * 100)}% of ${s.sells}` : "None yet", null,
        "The share of your sales that were made above what you paid."),
      tile("Fees paid", usd.format(s.commissions), null,
        "Half a cent per share, with a $1 minimum per order."),
      tile("Dividends", usd.format(S.account.dividends), null,
        "Cash paid to you by the companies whose shares you held. It is part of your return."),
      tile("Interest on cash", usd.format(S.account.interest), null,
        `Cash you are not using earns the central bank's rate, now ${(S.account.rate * 100).toFixed(2)}% a year, added after each close.`),
      tile("Days played", whole.format(s.periods), null, "Trading days completed in this game."),
    );
  }

  // One point per finished day, plus the day in progress up to this minute,
  // so the chart ends on the same figures as the tiles beside it.
  function performancePoints() {
    const start = S.account.start_cash, indexStart = S.account.index_start;
    const you = S.curve.map((p) => ({ time: p.time, value: (p.equity / start - 1) * 100 }));
    const index = S.curve.map((p) => ({ time: p.time, value: (p.index / indexStart - 1) * 100 }));
    const last = S.curve.length ? S.curve[S.curve.length - 1].time : 0;
    if (S.clock.time > last) {
      you.push({ time: S.clock.time, value: (S.account.equity / start - 1) * 100 });
      index.push({ time: S.clock.time, value: (S.last[S.idx[S.info.index]] / indexStart - 1) * 100 });
    }
    return { you, index };
  }

  function drawPerformanceChart() {
    const points = performancePoints();
    const enough = points.you.length >= 2;
    $("#perf-empty").hidden = enough;
    if (!enough || $("#tab-performance").hidden) return;
    const LC = window.LightweightCharts;
    if (!C.perf) {
      const format = { type: "custom", minMove: 0.01, formatter: (v) => sign(roundTo(v, 1)) + Math.abs(v).toFixed(1) + "%" };
      const chart = LC.createChart($("#perf-chart"), {
        autoSize: true,
        rightPriceScale: { scaleMargins: { top: 0.12, bottom: 0.12 } },
        timeScale: { timeVisible: false },
        crosshair: { mode: LC.CrosshairMode.Magnet },
        handleScroll: false, handleScale: false,
      });
      const index = chart.addLineSeries({ lineWidth: 2, priceLineVisible: false, priceFormat: format, title: "Index" });
      const you = chart.addLineSeries({ lineWidth: 2, priceLineVisible: false, priceFormat: format, title: "You" });
      chart.subscribeCrosshairMove((param) => {
        const node = $("#perf-readout");
        if (!param || !param.time) { node.textContent = ""; return; }
        const a = param.seriesData.get(you), b = param.seriesData.get(index);
        if (!a || !b) { node.textContent = ""; return; }
        node.textContent = `${fDay.format(new Date(param.time * 1000))}: you ${format.formatter(a.value)}, index ${format.formatter(b.value)}`;
      });
      C.perf = { chart, you, index };
      applyTheme();
    }
    C.perf.you.setData(points.you);
    C.perf.index.setData(points.index);
    C.perf.chart.timeScale().fitContent();
  }

  // ------------------------------------------------------------- order ticket

  const fee = (qty) => (qty > 0 ? Math.max(FEE_MIN, roundTo(qty * FEE_PER_SHARE, 2)) : 0);

  function ticketPrice() {
    const type = $("#order-type").value;
    if (type !== "market") return parseFloat($("#price").value) || 0;
    const f = S.focus && S.focus.symbol === S.symbol ? S.focus : null;
    if (f && f.bid) return S.side === "buy" ? f.ask : f.bid;
    return S.last[S.idx[S.symbol]] || 0;
  }

  function sharesFree() {
    const held = (S.positions.find((p) => p.symbol === S.symbol) || { qty: 0 }).qty;
    const committed = S.orders
      .filter((o) => o.status === "open" && o.side === "sell" && o.symbol === S.symbol)
      .reduce((sum, o) => sum + o.qty, 0);
    return { held, committed, free: Math.max(0, held - committed) };
  }

  function mostYouCanTrade() {
    if (S.side === "sell") return sharesFree().free;
    const available = S.account.cash - S.account.reserved;
    let price = ticketPrice();
    // A market order fills at the next price, which may be higher: leave room.
    if ($("#order-type").value === "market") price *= S.clock.open ? 1.005 : 1.03;
    if (!(price > 0)) return 0;
    return Math.max(0, Math.floor((available - FEE_MIN) / (price + FEE_PER_SHARE)));
  }

  function setSide(side) {
    S.side = side;
    for (const button of $$(".side-toggle button")) {
      button.setAttribute("aria-pressed", String(button.dataset.side === side));
    }
  }

  function resetTicketPrice() {
    const price = S.last[S.idx[S.symbol]];
    if (price) $("#price").value = price.toFixed(2);
  }

  function renderTicket() {
    if (!S.symbol || !S.account) return;
    const tradable = S.symbol !== S.info.index;
    const type = $("#order-type").value;
    const qty = parseInt($("#qty").value, 10) || 0;
    const price = ticketPrice();
    const buying = S.side === "buy";

    $("#ticket-symbol").textContent = tradable ? S.symbol : "";
    $("#price-field").hidden = type === "market";
    $("#tif-field").hidden = type === "market";
    $("#price-label").textContent = type === "stop" ? "Trigger price" : "Limit price";
    for (const node of $$("#ticket input, #ticket select, #ticket button")) node.disabled = !tradable;

    $("#est-label").textContent = buying ? "Estimated cost" : "Estimated to receive";
    const gross = qty * price;
    $("#est-value").textContent = qty && price ? usd.format(buying ? gross + fee(qty) : Math.max(0, gross - fee(qty))) : "";
    if (buying) {
      $("#avail-label").textContent = "Cash you can spend";
      $("#avail-value").textContent = usd.format(Math.max(0, S.account.cash - S.account.reserved));
    } else {
      const { held, committed } = sharesFree();
      $("#avail-label").textContent = "Shares you hold";
      $("#avail-value").textContent = whole.format(held) + (committed ? ` (${whole.format(committed)} in open orders)` : "");
    }

    const submit = $("#submit");
    submit.className = "btn " + (buying ? "btn-buy" : "btn-sell");
    submit.textContent = tradable ? `${buying ? "Buy" : "Sell"} ${qty ? whole.format(qty) + " " : ""}${S.symbol}` : "Not tradable";

    let note;
    if (!tradable) {
      note = "The index is a yardstick for the whole market, not something you can buy. Pick a company on the left.";
    } else if (type === "market") {
      note = S.clock.open
        ? "Fills at the next minute's price, which can differ a little from the one shown."
        : "The market is closed. This goes in at the next open, which is often at a different price.";
    } else if (type === "limit") {
      note = buying ? `Fills only at ${px(price)} or lower, whenever the price gets there.`
                    : `Fills only at ${px(price)} or higher, whenever the price gets there.`;
    } else {
      note = buying ? `Buys at the going price once it rises to ${px(price)}.`
                    : `Sells at the going price once it falls to ${px(price)}. Useful for limiting a loss.`;
    }
    $("#ticket-note").textContent = note;
  }

  function ticketMessage(kind, text) {
    if (!text) S.ticketOrder = null;
    const node = $("#ticket-msg");
    node.className = "ticket-msg " + kind;
    node.textContent = text;
  }

  async function submitOrder(event) {
    event.preventDefault();
    const qty = Number($("#qty").value);
    const type = $("#order-type").value;
    if (!Number.isInteger(qty) || qty < 1) {
      ticketMessage("bad", "Enter a whole number of shares, 1 or more.");
      return;
    }
    const args = { side: S.side, symbol: S.symbol, qty, type, tif: type === "market" ? "gtc" : $("#tif").value };
    if (type !== "market") {
      args.price = parseFloat($("#price").value);
      if (!(args.price > 0)) { ticketMessage("bad", "Enter a price above zero."); return; }
    }
    $("#submit").disabled = true;
    try {
      const result = await rpc("place_order", args);
      if (result.ok) {
        const whenText = type !== "market" ? "It waits until the price is reached."
          : S.clock.open ? "It fills within the next market minute." : "It fills when the market next opens.";
        ticketMessage("ok", `Order placed: ${S.side} ${whole.format(qty)} ${S.symbol}. ${whenText}`);
        S.ticketOrder = result.order.id;
      } else {
        S.ticketOrder = null;
        ticketMessage("bad", capital(result.error || "The order was not accepted") + ".");
      }
      applyState(await rpc("state"));
      saveGame();
    } catch (error) {
      ticketMessage("bad", String(error.message || error));
    } finally {
      $("#submit").disabled = false;
      renderTicket();
    }
  }

  async function cancelOrder(id) {
    await rpc("cancel_order", { id });
    applyState(await rpc("state"));
    saveGame();
  }

  // ------------------------------------------------------- choosing what to see

  async function selectSymbol(symbol, timeframe = S.tf) {
    const symbolChanged = symbol !== S.symbol;
    S.symbol = symbol;
    S.tf = timeframe;
    ui.symbol = symbol;
    ui.tf = timeframe;
    saveUi();
    S.bars = [];
    S.marks = [];
    S.notes = new Map();
    $("#chart-note").hidden = true;
    S.linesSig = "";
    C.fit = true;
    for (const button of $$("#timeframe button")) {
      button.setAttribute("aria-pressed", String(button.dataset.tf === timeframe));
    }
    if (symbolChanged) {
      // With no shares of this one to sell, go back to buying.
      if (S.side === "sell" && !S.positions.some((p) => p.symbol === symbol)) setSide("buy");
      resetTicketPrice();
      ticketMessage("", "");
    }
    renderLists();
    renderSymbolHead();
    renderTicket();

    const result = await rpc("set_chart", { symbol, timeframe });
    if (symbol !== S.symbol || timeframe !== S.tf) return;   // the player moved on
    S.focus = result.focus;
    S.profile = result.profile;
    C.chart.applyOptions({ timeScale: { timeVisible: !["1d", "1w"].includes(timeframe) } });
    applyChart(result.chart);
    drawPriceLines();
    renderSymbolHead();
    renderAbout();
    if (!$("#tab-company").hidden) renderCompany();
    renderTicket();
  }

  // -------------------------------------------------------------- the clock

  let busy = false;
  let carried = 0;
  let lastFrame = performance.now();

  function frame() {
    const now = performance.now();
    const elapsed = (now - lastFrame) / 1000;
    lastFrame = now;
    if (S.playing && !busy) {
      carried += elapsed * S.speed;
      const minutes = Math.min(Math.floor(carried), 120);
      if (minutes >= 1) {
        carried -= Math.floor(carried);
        run("advance", { minutes });
      }
    } else if (!S.playing) {
      carried = 0;
    }
    setTimeout(frame, 100);
  }

  async function run(command, args = {}) {
    if (busy) return;
    busy = true;
    try {
      applyState(await rpc(command, args));
    } catch (error) {
      console.error(error);
      S.playing = false;
      renderPlay();
      toast("The simulation hit a problem and was paused.");
    } finally {
      busy = false;
    }
  }

  async function jump(command, args) {
    for (const id of ["to-close", "next-day", "next-week"]) $("#" + id).disabled = true;
    while (busy) await new Promise((resolve) => setTimeout(resolve, 20));
    await run(command, args);
    for (const id of ["next-day", "next-week"]) $("#" + id).disabled = false;
    renderClock();
    saveGame();
  }

  function saveGame() {
    S.dirty = false;
    rpc("save").then((saved) => writeJson(SAVE_KEY, saved)).catch(() => {});
  }

  // ------------------------------------------------------------ starting up

  function begin(started) {
    S.info = started.info;
    S.tickers = started.info.companies.map((c) => c.ticker);
    S.idx = Object.fromEntries(started.info.symbols.map((s, i) => [s, i]));
    S.companies = Object.fromEntries(started.info.companies.map((c) => [c.ticker, c]));
    S.orders = [];
    S.posSig = "";
    S.symbol = null;
    S.playing = false;
    $("#app").hidden = false;
    if (!C.chart) { createChart(); applyTheme(); }
    buildLists();
    $("#watchlist").hidden = ui.list !== "list";
    $("#heatmap").hidden = ui.list === "list";
    for (const button of $$("#list-mode button")) {
      button.setAttribute("aria-pressed", String(button.dataset.mode === ui.list));
    }
    for (const button of $$(".toggle[data-sma]")) {
      button.setAttribute("aria-pressed", String(ui.sma.includes(Number(button.dataset.sma))));
    }
    setSide("buy");
    setNewsMode(ui.news);
    applyState(started.state);
    renderOrders();
    renderPlay();
    const first = S.idx[ui.symbol] !== undefined ? ui.symbol : S.tickers[0];
    return selectSymbol(first, ui.tf).then(() => {
      // The first time, go back to wherever the visitor was: Trade or Bots.
      if (!booted) { booted = true; setView(ui.view); }
      $("#loading").hidden = true;
      // A first visit starts with a short explanation of what this is.
      if (!ui.welcomed) { ui.welcomed = true; saveUi(); openHelp(); }
      if (started.outdated) toast("The market has been rebuilt since your last visit, so that game could not be continued. A new one was started.");
      else if (started.restore_failed) toast("Your last game could not be brought back, so a new one was started.");
      saveGame();
    });
  }

  let booted = false;

  function openHelp() {
    const dialog = $("#help-dialog");
    if (dialog.open) return;
    dialog.showModal();
    $("#help-close").focus();
    // The videos are linked only where they were shipped with the page.
    const videos = $("#help-videos");
    if (videos.dataset.checked) return;
    videos.dataset.checked = "1";
    fetch(videos.querySelector("a").href, { method: "HEAD" })
      .then((response) => { videos.hidden = !response.ok; })
      .catch(() => {});
  }
  const randomSeed = () => 1 + Math.floor(Math.random() * 999999);

  async function boot() {
    showLoading("Starting…");
    try {
      if (!window.LightweightCharts) throw new Error("The charting library did not load.");
      if (worker) worker.terminate();
      waiting.clear();
      startWorker();
      const saved = readJson(SAVE_KEY);
      const started = await rpc("start", {
        seed: saved ? saved.seed : randomSeed(), cash: saved ? saved.cash : 100000, saved });
      await begin(started);
    } catch (error) {
      failLoading(error);
    }
  }

  async function newGame(seed, cash) {
    S.playing = false;
    renderPlay();
    while (busy) await new Promise((resolve) => setTimeout(resolve, 20));
    busy = true;
    showLoading("Simulating a year of market history…");
    $("#loading-hint").textContent = "";
    try {
      const started = await rpc("start", { seed, cash });
      ticketMessage("", "");
      await begin(started);
    } catch (error) {
      failLoading(error);
    } finally {
      busy = false;
    }
  }

  function bind() {
    $("#play").addEventListener("click", () => { S.playing = !S.playing; renderPlay(); if (!S.playing) saveGame(); });
    for (const button of $$("#speed button")) {
      button.addEventListener("click", () => { S.speed = ui.speed = Number(button.dataset.speed); saveUi(); renderPlay(); });
    }
    $("#to-close").addEventListener("click", () => jump("to_close"));
    $("#next-day").addEventListener("click", () => jump("next_day", { days: 1 }));
    $("#next-week").addEventListener("click", () => jump("next_day", { days: 5 }));

    document.addEventListener("keydown", (event) => {
      const tag = (event.target.tagName || "").toLowerCase();
      if (event.code !== "Space" || ["input", "select", "button", "textarea", "a"].includes(tag)) return;
      if (document.querySelector("dialog[open]") || !S.info || ui.view !== "trade") return;
      event.preventDefault();
      $("#play").click();
    });

    $("#theme").addEventListener("click", () => { ui.theme = isDark() ? "light" : "dark"; saveUi(); applyTheme(); });
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyTheme);

    for (const button of $$("#list-mode button")) {
      button.addEventListener("click", () => {
        ui.list = button.dataset.mode;
        saveUi();
        $("#watchlist").hidden = ui.list !== "list";
        $("#heatmap").hidden = ui.list === "list";
        for (const other of $$("#list-mode button")) other.setAttribute("aria-pressed", String(other === button));
      });
    }

    for (const button of $$("#timeframe button")) {
      button.addEventListener("click", () => selectSymbol(S.symbol, button.dataset.tf));
    }
    for (const button of $$(".toggle[data-sma]")) {
      button.addEventListener("click", () => {
        const n = Number(button.dataset.sma);
        ui.sma = ui.sma.includes(n) ? ui.sma.filter((x) => x !== n) : [...ui.sma, n];
        saveUi();
        button.setAttribute("aria-pressed", String(ui.sma.includes(n)));
        drawAverages();
      });
    }

    for (const tab of $$("#tabs button")) {
      tab.addEventListener("click", () => openTab(tab.dataset.tab));
    }
    $("#about-more").addEventListener("click", () => openTab("company"));
    for (const button of $$("#news-mode button")) {
      button.addEventListener("click", () => { setNewsMode(button.dataset.mode); saveUi(); });
    }

    for (const button of $$(".side-toggle button")) {
      button.addEventListener("click", () => { setSide(button.dataset.side); ticketMessage("", ""); renderTicket(); });
    }
    $("#order-type").addEventListener("change", () => { resetTicketPrice(); renderTicket(); });
    $("#qty").addEventListener("input", renderTicket);
    $("#price").addEventListener("input", renderTicket);
    $("#qty-max").addEventListener("click", () => { $("#qty").value = mostYouCanTrade(); renderTicket(); });
    $("#qty-half").addEventListener("click", () => { $("#qty").value = Math.floor(mostYouCanTrade() / 2); renderTicket(); });
    $("#ticket").addEventListener("submit", submitOrder);

    $("#help").addEventListener("click", openHelp);
    const dialog = $("#new-game-dialog");
    $("#new-game").addEventListener("click", () => {
      $("#ng-seed").value = randomSeed();
      $("#ng-cash").value = String(S.info ? S.info.start_cash : 100000);
      dialog.showModal();
    });
    $("#ng-cancel").addEventListener("click", () => dialog.close());
    $("#new-game-form").addEventListener("submit", (event) => {
      event.preventDefault();
      const seed = parseInt($("#ng-seed").value, 10);
      if (!(seed >= 1)) return;
      dialog.close();
      newGame(seed, Number($("#ng-cash").value));
    });

    for (const button of $$("#view button")) {
      button.addEventListener("click", () => setView(button.dataset.view));
    }
    $("#bot-toggle").addEventListener("click", async () => {
      if (S.bot && S.bot.running) { stopBot(); return; }
      const script = await Playground.scripts.load($("#bot-pick").value);
      if (script) startBot(script.source, script.name);
    });
    $("#bot-edit").addEventListener("click", () => {
      if (Playground.scripts) Playground.scripts.open($("#bot-pick").value);
      setView("bots");
    });

    $("#loading-retry").addEventListener("click", boot);
    setInterval(() => { if (S.dirty && S.info && !busy) saveGame(); }, 4000);
  }

  // What the Bots view (bots.js) borrows from this file.
  const Playground = window.Playground = {
    $, $$, h, svg, readJson, writeJson, usd, whole, px, pct, sign, signedUsd, roundTo, tone, arrow,
    capital, paint, fDay, when, toast, colours, chartLook, faultText, renderLog, randomSeed,
    ui, setView, openTab, startBot, fillBotPick,
    onTheme: (listener) => themeListeners.push(listener),
    onView: (listener) => viewListeners.push(listener),
    scripts: null,     // set by bots.js: list(), current(), load(id), open(id)
  };

  if (ui.theme) document.documentElement.dataset.theme = ui.theme;
  bind();
  frame();
  boot();
})();
