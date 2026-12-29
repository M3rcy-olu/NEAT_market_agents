/* Market Playground: the Bots view.

   A bot is a short Python script.  This file keeps the visitor's scripts,
   shows the editor, and sends a script to be tested.  The tests run in a
   background worker of their own (worker.js, lab.py), apart from the game,
   so stopping a test is simply a matter of throwing that worker away. */

(() => {
  "use strict";

  const P = window.Playground;
  if (!P) return;
  const { $, $$, h, svg, readJson, writeJson, usd, whole, px, pct, sign, signedUsd, roundTo, tone,
          arrow, fDay, toast, colours, chartLook, faultText, renderLog, randomSeed } = P;

  const KEY = "marketPlayground.bots.v1";
  const MARKETS = 20;          // how many markets "Test on 20 markets" uses
  const EXAMPLES = [
    { id: "trend_follower", name: "Trend follower", about: "Own what is rising, drop what is not" },
    { id: "buy_and_hold", name: "Buy and hold", about: "Buy everything once. The bot to beat" },
    { id: "dip_buyer", name: "Dip buyer", about: "Buy after a hard fall, sell the bounce" },
    { id: "earnings_watcher", name: "Earnings watcher", about: "Reads the news, buys good reports" },
    { id: "income_investor", name: "Income investor", about: "Holds the biggest dividend payers" },
    { id: "opening_breakout", name: "Opening breakout", about: "Trades within the day, every 15 minutes" },
  ];
  const BLANK = `"""My bot

Describe the idea here.
"""

TICKER = "ORBX"


def on_bar(ctx):
    # Runs at every close.  Look at the market through ctx, then place orders.
    price = ctx.price(TICKER)
    average = ctx.sma(TICKER, 20)

    if price > average and not ctx.position(TICKER):
        ctx.target(TICKER, 0.5)          # put half the account in it
    elif price < average and ctx.position(TICKER):
        ctx.sell(TICKER)                 # sell all of it

    ctx.log(TICKER, round(price, 2), "20-day average", round(average, 2))
`;
  const NOTE = "Each market has a year of history before the bot starts, so averages have prices to work with.";
  const PERIODS = { 63: "3 months", 126: "6 months", 252: "1 year", 504: "2 years", 1260: "5 years" };

  // ------------------------------------------------------------------- state

  const store = Object.assign(
    { scripts: [], current: "example:trend_follower", seed: null, days: 252, cash: 100000 },
    readJson(KEY) || {});
  const save = () => writeJson(KEY, store);

  const L = {
    ready: false, cm: null, setting: false, saveTimer: null, fault: null,
    loaded: null,             // the id of the script the editor is showing
    worker: null, waiting: new Map(), seq: 0, warm: false,
    running: null,            // "test" or "markets" while the tester is busy
    result: null, stock: null, stockData: null, markets: null,
    equity: null, price: null,
  };
  const sources = new Map();  // example id -> its code

  const mine = (id) => store.scripts.find((script) => script.id === id);
  const exampleOf = (id) => EXAMPLES.find((example) => "example:" + example.id === id);

  async function loadExample(id) {
    if (!sources.has(id)) {
      const response = await fetch(`../examples/bots/${id}.py`);
      if (!response.ok) throw new Error(`Could not load the example (${response.status})`);
      sources.set(id, (await response.text()).replace(/\r\n/g, "\n"));
    }
    return sources.get(id);
  }

  // What a script says about itself: the first line of its opening comment
  // after the title.
  function describe(source) {
    const match = /^\s*(?:"""|''')([\s\S]*?)(?:"""|''')/.exec(source);
    if (!match) return "";
    const lines = match[1].split("\n").map((line) => line.trim()).filter(Boolean);
    return lines[1] || "";
  }

  function uniqueName(wanted) {
    const taken = new Set(store.scripts.map((script) => script.name));
    if (!taken.has(wanted)) return wanted;
    for (let n = 2; ; n++) if (!taken.has(`${wanted} ${n}`)) return `${wanted} ${n}`;
  }

  // ------------------------------------------------------- talking to Python

  function startLab() {
    const worker = new Worker("worker.js");
    worker.onmessage = ({ data }) => {
      if (data.type === "status") { if (!L.warm && L.running) note(data.text); return; }
      const entry = L.waiting.get(data.id);
      if (!entry) return;
      if (data.type === "progress") { if (entry.progress) entry.progress(data.done, data.total); return; }
      L.waiting.delete(data.id);
      if (data.ok) entry.resolve(data.result);
      else entry.reject(new Error(data.error));
    };
    worker.onerror = (event) => {
      const error = new Error(event.message || "The bot tester could not be loaded.");
      for (const entry of L.waiting.values()) entry.reject(error);
      L.waiting.clear();
    };
    L.worker = worker;
    L.warm = false;
    lab("ready").then(() => { L.warm = true; }).catch(() => {});
  }

  function lab(cmd, args = {}, progress) {
    return new Promise((resolve, reject) => {
      const id = ++L.seq;
      L.waiting.set(id, { resolve, reject, progress });
      L.worker.postMessage({ id, cmd, args, lab: true });
    });
  }

  // Python cannot be interrupted, so stopping means starting afresh.
  function stopLab() {
    L.worker.terminate();
    const stopped = Object.assign(new Error("stopped"), { stopped: true });
    for (const entry of L.waiting.values()) entry.reject(stopped);
    L.waiting.clear();
    if (L.result) L.result.gone = true;      // its charts went with the worker
    startLab();
  }

  // ------------------------------------------------------------- the editor

  function createEditor() {
    const textarea = $("#editor-text");
    if (window.CodeMirror) {
      L.cm = window.CodeMirror.fromTextArea(textarea, {
        mode: "python", theme: "playground", lineNumbers: true,
        indentUnit: 4, tabSize: 4, indentWithTabs: false,
        screenReaderLabel: "The bot's code, in Python",
        extraKeys: {
          Tab: (cm) => {
            if (cm.somethingSelected()) cm.indentSelection("add");
            else cm.replaceSelection(" ".repeat(4 - (cm.getCursor().ch % 4)), "end");
          },
          "Shift-Tab": (cm) => cm.indentSelection("subtract"),
          "Ctrl-Enter": () => runTest(),
          "Cmd-Enter": () => runTest(),
          Esc: () => $("#lab-run").focus(),     // a way out for keyboard users
        },
      });
      L.cm.on("change", () => { if (!L.setting) edited(); });
      return;
    }
    // Without the editor library, a plain text box still does the job.
    textarea.addEventListener("input", edited);
    textarea.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); runTest(); }
      if (event.key !== "Tab" || event.shiftKey) return;
      event.preventDefault();
      textarea.setRangeText("    ", textarea.selectionStart, textarea.selectionEnd, "end");
      edited();
    });
  }

  const getCode = () => (L.cm ? L.cm.getValue() : $("#editor-text").value);

  function setCode(text) {
    clearFault();
    L.setting = true;
    if (L.cm) { L.cm.setValue(text); L.cm.clearHistory(); }
    else $("#editor-text").value = text;
    L.setting = false;
  }

  const status = (text) => { $("#script-status").textContent = text; };

  function edited() {
    clearFault();
    if (!L.loaded) return;
    if (!mine(L.loaded)) {
      // An example was changed: from here on it is the visitor's own copy.
      const example = exampleOf(L.loaded) || EXAMPLES[0];
      const script = { id: "bot:" + Date.now().toString(36), name: uniqueName(example.name + " (mine)"),
                       source: getCode() };
      store.scripts.unshift(script);
      store.current = L.loaded = script.id;
      save();
      showCurrent();
      status("This is now your own copy of the example.");
      return;
    }
    status("Saving…");
    clearTimeout(L.saveTimer);
    L.saveTimer = setTimeout(flush, 400);
  }

  // Keep what is in the editor.  Only ever for the script the editor is
  // really showing: never while another one is still being loaded into it.
  function flush() {
    clearTimeout(L.saveTimer);
    L.saveTimer = null;
    const script = mine(L.loaded);
    if (!script) return;
    if (script.source !== getCode()) { script.source = getCode(); save(); renderList(); }
    status("Saved in this browser");
  }

  // The name, the buttons and the list, for whichever script is open.
  function showCurrent() {
    const script = mine(store.current);
    const example = exampleOf(store.current);
    const name = $("#script-name");
    name.value = script ? script.name : example.name;
    name.readOnly = !script;
    name.title = script ? "Rename this bot" : "";
    const remove = $("#script-delete");
    remove.hidden = !script;
    remove.textContent = "Delete";
    status(script ? "Saved in this browser" : "An example. Change anything and it becomes your own copy.");
    renderList();
    P.fillBotPick(store.current);     // the bot being worked on is the one to offer in the game
  }

  async function select(id, focus) {
    flush();
    let source;
    if (mine(id)) source = mine(id).source;
    else {
      const example = exampleOf(id) || EXAMPLES[0];
      id = "example:" + example.id;
      try { source = await loadExample(example.id); }
      catch (error) { toast("That example could not be loaded. Check your internet connection."); return; }
    }
    L.loaded = null;
    store.current = id;
    save();
    setCode(source);
    L.loaded = id;
    showCurrent();
    if (focus && L.cm) L.cm.focus();
  }

  function renderList() {
    const row = (id, name, about) => {
      const node = h("button", { type: "button", class: "script-row", "aria-current": String(id === store.current) },
        h("b", { text: name }), about ? h("span", { text: about }) : null);
      node.addEventListener("click", () => select(id, true));
      return node;
    };
    const nodes = [];
    if (store.scripts.length) {
      nodes.push(h("div", { class: "script-group", text: "My bots" }));
      for (const script of store.scripts) nodes.push(row(script.id, script.name, describe(script.source)));
    }
    nodes.push(h("div", { class: "script-group", text: "Examples" }));
    for (const example of EXAMPLES) nodes.push(row("example:" + example.id, example.name, example.about));
    $("#script-list").replaceChildren(...nodes);
  }

  // --------------------------------------------------- mistakes in the code

  function showFault(fault) {
    clearFault();
    L.fault = { line: fault.line, handle: null };
    const box = $("#editor-error");
    box.replaceChildren(h("span", { text: faultText(fault) }), fault.code ? h("code", { text: fault.code }) : null);
    box.hidden = false;
    if (L.cm && fault.line && fault.line <= L.cm.lineCount()) {
      L.fault.handle = L.cm.addLineClass(fault.line - 1, "background", "cm-error-line");
      L.cm.scrollIntoView({ line: fault.line - 1, ch: 0 }, 60);
    }
  }

  function clearFault() {
    if (!L.fault) return;
    if (L.cm && L.fault.handle) L.cm.removeLineClass(L.fault.handle, "background", "cm-error-line");
    L.fault = null;
    $("#editor-error").hidden = true;
  }

  function goToFault() {
    if (!L.fault || !L.cm) return;
    if (L.fault.line) L.cm.setCursor(L.fault.line - 1, 0);
    L.cm.focus();
  }

  // ---------------------------------------------------------------- running

  const note = (text) => { $("#lab-note").textContent = text; };
  const setProgress = (share) => { $("#lab-progress i").style.width = `${Math.round(Math.min(share, 1) * 100)}%`; };
  const currentName = () => $("#script-name").value.trim() || "Bot";

  function setRunning(kind) {
    L.running = kind;
    const run = $("#lab-run");
    run.textContent = kind ? "Stop" : "Run test";
    run.classList.toggle("btn-primary", !kind);
    $("#lab-many").disabled = Boolean(kind);
    $("#lab-live").disabled = Boolean(kind);
    $("#lab-progress").hidden = !kind;
    if (kind) setProgress(0);
  }

  function settings() {
    const seed = parseInt($("#lab-seed").value, 10);
    if (!(seed >= 1)) { $("#lab-seed").focus(); return null; }
    const days = Number($("#lab-days").value), cash = Number($("#lab-cash").value);
    Object.assign(store, { seed, days, cash });
    save();
    return { seed, days, cash };
  }

  async function runTest() {
    if (L.running) { stopLab(); return; }
    const chosen = settings();
    if (!chosen) return;
    flush();
    clearFault();
    setRunning("test");
    note(L.warm ? "Building the market…" : "Getting the tester ready…");
    const began = performance.now();
    try {
      const result = await lab("run", { source: getCode(), name: currentName(), ...chosen },
        (done, total) => { setProgress(done / total); note(`Day ${done} of ${total}`); });
      showResult(result);
      const seconds = (performance.now() - began) / 1000;
      note(result.error || result.stopped ? NOTE : `Tested in ${seconds.toFixed(1)} seconds. ${NOTE}`);
    } catch (error) {
      if (error.stopped) note("Stopped. " + NOTE);
      else { console.error(error); note("The tester hit a problem and could not finish. Try again."); }
    } finally {
      setRunning(null);
    }
  }

  async function runMarkets() {
    if (L.running) return;
    const chosen = settings();
    if (!chosen) return;
    flush();
    clearFault();
    const seeds = new Set();
    while (seeds.size < MARKETS) seeds.add(randomSeed());
    L.markets = { rows: [], total: MARKETS, days: chosen.days, name: currentName(), done: false };
    openTab("markets");
    renderMarkets();
    setRunning("markets");
    const source = getCode();
    let n = 0;
    try {
      for (const seed of seeds) {
        note(`Market ${n + 1} of ${MARKETS}`);
        const at = n;
        const result = await lab("run", { source, name: L.markets.name, seed, days: chosen.days,
                                          cash: chosen.cash, brief: true },
          (done, total) => setProgress((at + done / total) / MARKETS));
        if (result.error || result.stopped) {
          if (result.error) showFault(result.error);
          note(`The bot stopped in market ${seed}, so the comparison was not finished.`);
          return;
        }
        const s = result.stats;
        L.markets.rows.push({ seed, bot: s.total_return, index: s.benchmark_return, diff: s.excess_return,
                              drop: s.max_drawdown, trades: s.orders_filled });
        n += 1;
        setProgress(n / MARKETS);
        renderMarkets();
      }
      L.markets.done = true;
      renderMarkets();
      note(NOTE);
    } catch (error) {
      if (error.stopped) note("Stopped. " + NOTE);
      else { console.error(error); note("The tester hit a problem and could not finish. Try again."); }
    } finally {
      setRunning(null);
    }
  }

  async function runLive() {
    flush();
    clearFault();
    const name = currentName();
    let result;
    try { result = await P.startBot(getCode(), name); }
    catch (error) { console.error(error); toast("The bot could not be started."); return; }
    if (!result.ok) { showFault(result.error); return; }
    P.setView("trade");
    P.openTab("bot");
    toast(`${name} is now trading in your game. Press Play to let time pass.`);
  }

  // ----------------------------------------------------------------- results

  function openTab(name) {
    for (const tab of $$("#lab-tabs button")) {
      tab.setAttribute("aria-selected", String(tab.dataset.tab === name));
      $("#lab-" + tab.dataset.tab).hidden = tab.dataset.tab !== name;
    }
    if (name === "result") drawEquity();
    if (name === "trades") drawStock();
    if (name === "markets") drawMarketsChart();
  }

  function showResult(result) {
    L.result = result;
    if (result.error) showFault(result.error);
    renderSummary();
    drawEquity();
    renderStocks();
    renderOutput();
    // Something that broke at once has nothing to chart: show what it said.
    openTab(result.days_run < 1 && (result.error || result.log.length) ? "output" : "result");
  }

  function renderSummary() {
    const r = L.result, s = r.stats;
    const first = r.curve[0], last = r.curve[r.curve.length - 1];
    const days = `${whole.format(r.days_run)} trading day${r.days_run === 1 ? "" : "s"}`;
    let headline = `Market ${r.seed} · ${days} · ${fDay.format(new Date(first.time * 1000))} to ${fDay.format(new Date(last.time * 1000))}`;
    if (r.error) headline += ` · stopped early by a mistake in the code`;
    else if (r.stopped) headline += ` · ${r.stopped}`;
    $("#lab-headline").textContent = headline;

    const tile = (label, text, value, explain) => {
      const node = h("span", { class: "tile-value", text });
      if (value != null) node.classList.add(tone(value));
      return h("div", { class: "tile", title: explain || "" }, h("span", { class: "label", text: label }), node);
    };
    const signed = (v) => arrow(roundTo(v, 4)) + pct(v);
    $("#lab-tiles").replaceChildren(
      tile("Bot's return", signed(s.total_return), roundTo(s.total_return, 4),
        "How much the account grew or shrank over the test."),
      tile("Market index", signed(s.benchmark_return), roundTo(s.benchmark_return, 4),
        "What simply owning every stock equally would have made, dividends included."),
      tile("Bot against index", signed(s.excess_return), roundTo(s.excess_return, 4),
        "The bot's return minus the index's. Above zero means it beat the market."),
      tile("Worst drop", pct(s.max_drawdown), null,
        "The biggest fall in the account from a high point to a later low."),
      tile("Trades", whole.format(s.orders_filled), null,
        r.rejected ? `${r.rejected} more orders were turned down. See Output.` : "Orders that were filled."),
      tile("Profitable sales", s.sells ? `${Math.round(s.win_rate * 100)}% of ${whole.format(s.sells)}` : "None", null,
        "The share of sales made above what was paid."),
      tile("Fees paid", usd.format(s.commissions), null, "Half a cent per share, with a $1 minimum per order."),
      tile("Time invested", `${Math.round(s.exposure * 100)}%`, null,
        "How much of the account was in shares on an average day. The rest sat in cash."),
      tile("Dividends", usd.format(s.dividends), null,
        "Cash the companies paid on the shares the bot held. It is part of the bot's return."),
      tile("Interest on cash", usd.format(s.interest), null,
        "Cash the bot left idle earned the central bank's rate. A bot that sits in cash still earns this."),
    );
  }

  const percentFormat = { type: "custom", minMove: 0.01,
                          formatter: (v) => sign(roundTo(v, 1)) + Math.abs(v).toFixed(1) + "%" };
  const visible = (id) => !$("#view-bots").hidden && !$(id).hidden;

  function drawEquity() {
    const r = L.result;
    const enough = Boolean(r && r.curve.length >= 2);
    const empty = $("#lab-empty");
    empty.hidden = enough;
    if (r && !enough) empty.textContent = "The bot stopped before it finished a day, so there is nothing to draw yet.";
    if (!enough || !visible("#lab-result")) return;
    const LC = window.LightweightCharts;
    if (!L.equity) {
      const chart = LC.createChart($("#lab-chart"), {
        autoSize: true,
        rightPriceScale: { scaleMargins: { top: 0.12, bottom: 0.12 } },
        timeScale: { timeVisible: false },
        crosshair: { mode: LC.CrosshairMode.Magnet },
        handleScroll: false, handleScale: false,
      });
      const index = chart.addLineSeries({ lineWidth: 2, priceLineVisible: false, priceFormat: percentFormat, title: "Index" });
      const bot = chart.addLineSeries({ lineWidth: 2, priceLineVisible: false, priceFormat: percentFormat, title: "Bot" });
      chart.subscribeCrosshairMove((param) => {
        const node = $("#lab-readout");
        const a = param && param.time ? param.seriesData.get(bot) : null;
        const b = param && param.time ? param.seriesData.get(index) : null;
        node.textContent = a && b
          ? `${fDay.format(new Date(param.time * 1000))}: bot ${percentFormat.formatter(a.value)}, index ${percentFormat.formatter(b.value)}`
          : "";
      });
      L.equity = { chart, bot, index };
      restyle();
    }
    const first = r.curve[0];
    L.equity.bot.setData(r.curve.map((p) => ({ time: p.time, value: (p.equity / first.equity - 1) * 100 })));
    L.equity.index.setData(r.curve.map((p) => ({ time: p.time, value: (p.index / first.index - 1) * 100 })));
    L.equity.chart.timeScale().fitContent();
  }

  // ----------------------------------------------- trades, stock by stock

  function renderStocks() {
    const r = L.result;
    $("#count-lab-trades").textContent = r.fills_total ? whole.format(r.fills_total) : "";
    L.stock = null;
    L.stockData = null;
    const body = $("#rows-lab-stocks");
    if (!r.traded.length) {
      body.replaceChildren(h("tr", { class: "empty" }, h("td", { colspan: 3, text: "The bot did not trade in this test." })));
      $("#lab-trades-empty").hidden = false;
      $("#lab-trades-empty").textContent = "No trades to show. If you expected some, look under Output for orders that were turned down.";
      $("#lab-stock").textContent = "";
      return;
    }
    body.replaceChildren(...r.traded.map((row) => {
      const profit = roundTo(row.profit, 2);
      const cell = h("td", { class: "num " + tone(profit), text: arrow(profit) + signedUsd(profit) });
      const node = h("tr", { class: "clickable", "data-symbol": row.symbol, title: row.name },
        h("td", null, h("b", { text: row.symbol }), row.held ? h("span", { class: "muted", text: `  holds ${whole.format(row.held)}` }) : null),
        h("td", { class: "num", text: whole.format(row.trades) }), cell);
      node.addEventListener("click", () => showStock(row.symbol));
      return node;
    }));
    showStock(r.traded[0].symbol);
  }

  async function showStock(symbol) {
    L.stock = symbol;
    for (const row of $$("#rows-lab-stocks tr")) row.setAttribute("aria-current", String(row.dataset.symbol === symbol));
    let data;
    try { data = await lab("chart", { symbol }); }
    catch (error) {
      if (L.stock === symbol) $("#lab-trade-readout").textContent = "Run the test again to see this chart.";
      return;
    }
    if (L.stock !== symbol) return;
    L.stockData = data;
    drawStock();
  }

  const stockReadout = (text) => { $("#lab-trade-readout").textContent = text; };

  function drawStock() {
    const data = L.stockData;
    if (data) $("#lab-trades-empty").hidden = true;
    if (!data || !visible("#lab-trades")) return;
    const LC = window.LightweightCharts;
    if (!L.price) {
      const chart = LC.createChart($("#lab-price-chart"), {
        autoSize: true,
        rightPriceScale: { scaleMargins: { top: 0.16, bottom: 0.16 } },
        timeScale: { timeVisible: false, rightOffset: 2 },
        crosshair: { mode: LC.CrosshairMode.Normal },
      });
      const candle = chart.addCandlestickSeries({ borderVisible: false, priceLineVisible: false });
      chart.subscribeCrosshairMove((param) => {
        const shown = L.stockData;
        if (!shown) return;
        if (!param || !param.time) { stockReadout(`The bot started on ${fDay.format(new Date(shown.start * 1000))}`); return; }
        const bar = param.seriesData.get(candle);
        const parts = [fDay.format(new Date(param.time * 1000))];
        if (bar) parts.push(`closed at ${px(bar.close)}`);
        for (const trade of shown.trades) {
          if (trade.time !== param.time) continue;
          parts.push(`${trade.side === "buy" ? "bought" : "sold"} ${whole.format(trade.qty)} at ${px(trade.price)}`);
        }
        stockReadout(parts.join(" · "));
      });
      L.price = { chart, candle };
      restyle();
    }
    $("#lab-stock").textContent = `${data.symbol} · ${data.name}`;
    stockReadout(`The bot started on ${fDay.format(new Date(data.start * 1000))}`);
    L.price.candle.setData(data.t.map((time, i) => (
      { time, open: data.o[i], high: data.h[i], low: data.l[i], close: data.c[i] })));
    drawMarkers();
    L.price.chart.timeScale().fitContent();
  }

  // Buys sit under the bar, sales above it, each with its letter.
  function drawMarkers() {
    if (!L.price || !L.stockData) return;
    const c = colours();
    const times = (n) => (n > 1 ? `×${n}` : "");
    L.price.candle.setMarkers(L.stockData.trades.map((trade) => (trade.side === "buy"
      ? { time: trade.time, position: "belowBar", shape: "arrowUp", color: c.up, text: "B" + times(trade.count) }
      : { time: trade.time, position: "aboveBar", shape: "arrowDown", color: c.down, text: "S" + times(trade.count) })));
  }

  function restyle() {
    const c = colours(), look = chartLook();
    if (L.equity) {
      L.equity.chart.applyOptions(look);
      L.equity.bot.applyOptions({ color: c.s1 });
      L.equity.index.applyOptions({ color: c.muted });
    }
    if (L.price) {
      L.price.chart.applyOptions(look);
      L.price.candle.applyOptions({ upColor: c.up, downColor: c.down, wickUpColor: c.up, wickDownColor: c.down });
      drawMarkers();
    }
  }

  // ------------------------------------------------------------------ output

  function renderOutput() {
    const r = L.result;
    const lines = r.log.slice();
    const last = r.curve[r.curve.length - 1].time;
    if (r.log_dropped) {
      lines.push({ time: last, text: `… and ${whole.format(r.log_dropped)} more lines, which were not kept. Print less often to see them all.` });
    }
    if (r.error) lines.push({ time: last, text: "Stopped. " + faultText(r.error), bad: true });
    if (r.stopped) lines.push({ time: last, text: r.stopped, bad: true });
    $("#count-lab-output").textContent = lines.length ? whole.format(lines.length) : "";
    renderLog($("#lab-log"), lines,
      "The bot printed nothing. Use ctx.log(...) or print(...) in your code to see values here.", false);
  }

  // ------------------------------------------------------------ many markets

  function renderMarkets() {
    const m = L.markets;
    const rows = m.rows.slice().sort((a, b) => a.diff - b.diff);
    const n = rows.length;
    const period = PERIODS[m.days] || `${m.days} days`;
    $("#markets-headline").textContent = m.done
      ? `${m.name}, trading for ${period} in each of ${n} markets it had never seen.`
      : `Testing ${m.name} for ${period} in each market: ${n} of ${m.total} done.`;

    const tile = (label, text, value, explain) => {
      const node = h("span", { class: "tile-value", text });
      if (value != null) node.classList.add(tone(value));
      return h("div", { class: "tile", title: explain || "" }, h("span", { class: "label", text: label }), node);
    };
    const signed = (v) => arrow(roundTo(v, 4)) + pct(v, 1);
    const mean = (key) => rows.reduce((sum, row) => sum + row[key], 0) / Math.max(n, 1);
    const tiles = $("#markets-tiles");
    if (!n) tiles.replaceChildren();
    else {
      const ahead = rows.filter((row) => row.diff > 0).length;
      tiles.replaceChildren(
        tile("Beat the index in", `${ahead} of ${n}`, null,
          "In how many markets the bot finished ahead of the index. By luck alone it would be about half."),
        tile("On average", signed(mean("diff")), roundTo(mean("diff"), 4),
          "The bot's return minus the index's, averaged over the markets."),
        tile("Bot's average return", signed(mean("bot")), roundTo(mean("bot"), 4), ""),
        tile("Index's average return", signed(mean("index")), roundTo(mean("index"), 4), ""),
        tile("Best market", signed(rows[n - 1].diff), roundTo(rows[n - 1].diff, 4), "Against the index."),
        tile("Worst market", signed(rows[0].diff), roundTo(rows[0].diff, 4), "Against the index."),
      );
    }

    $("#markets-table").hidden = !n;
    $("#rows-markets").replaceChildren(...rows.slice().reverse().map((row) => {
      const open = h("button", { type: "button", class: "btn-link", text: String(row.seed), title: "Open this test" });
      open.addEventListener("click", () => openMarket(row.seed));
      const cell = (v) => h("td", { class: "num " + tone(roundTo(v, 4)), text: arrow(roundTo(v, 4)) + pct(v, 1) });
      return h("tr", null, h("td", null, open), cell(row.bot), cell(row.index), cell(row.diff),
        h("td", { class: "num", text: pct(row.drop, 1) }), h("td", { class: "num", text: whole.format(row.trades) }));
    }));
    marketsReadout(null);
    drawMarketsChart();
  }

  function marketsReadout(row) {
    const node = $("#markets-readout");
    if (!L.markets || !L.markets.rows.length) { node.textContent = "\u00a0"; return; }
    node.textContent = row
      ? `Market ${row.seed}: bot ${pct(row.bot, 1)}, index ${pct(row.index, 1)}, ${arrow(row.diff)}${pct(row.diff, 1)} against the index. Click to open this test.`
      : "Each bar is one market: how far the bot finished ahead of the index (▲ above the line) or behind it (▼ below).";
  }

  function openMarket(seed) {
    if (L.running) return;
    $("#lab-seed").value = seed;
    openTab("result");
    runTest();
  }

  // One bar per market, lowest to highest, growing from the zero line.
  function drawMarketsChart() {
    const box = $("#markets-chart");
    const m = L.markets;
    if (!m || !m.rows.length) { box.replaceChildren(); return; }
    if (!visible("#lab-markets")) return;
    const width = box.clientWidth, height = box.clientHeight;
    if (width < 80) return;
    const rows = m.rows.slice().sort((a, b) => a.diff - b.diff);
    const values = rows.map((row) => row.diff * 100);
    const pad = { left: 46, right: 6, top: 18, bottom: 18 };
    let low = Math.min(0, ...values), high = Math.max(0, ...values);
    if (high - low < 2) { low -= 1; high += 1; }
    const span = high - low;
    const step = [0.5, 1, 2, 5, 10, 20, 50, 100, 200].find((s) => span / s <= 5) || 500;
    const plotW = width - pad.left - pad.right, plotH = height - pad.top - pad.bottom;
    const y = (v) => pad.top + ((high - v) / span) * plotH;
    const band = plotW / m.total;
    const barW = Math.max(2, Math.min(band - 2, 34));

    const root = svg("svg", { viewBox: `0 0 ${width} ${height}`, width, height });
    for (let tick = Math.ceil(low / step) * step; tick <= high + 1e-9; tick += step) {
      const value = roundTo(tick, 2);
      root.append(svg("line", { class: value === 0 ? "zero-line" : "grid-line",
                                x1: pad.left, x2: width - pad.right, y1: y(value), y2: y(value) }));
      const label = svg("text", { x: pad.left - 8, y: y(value) + 4, "text-anchor": "end" });
      label.textContent = sign(value) + Math.abs(value) + "%";
      root.append(label);
    }

    rows.forEach((row, i) => {
      const value = values[i];
      const x = pad.left + i * band + (band - barW) / 2;
      const y0 = y(0), y1 = y(value);
      const tall = Math.abs(y1 - y0);
      const r = Math.min(4, barW / 2, tall);
      const dir = value >= 0 ? 1 : -1;       // which way the bar grows on screen: up is -y
      const tip = y1 + dir * r;
      const path = tall < 0.5
        ? `M${x},${y0 - 0.75}h${barW}v1.5h${-barW}z`
        : `M${x},${y0}L${x},${tip}Q${x},${y1} ${x + r},${y1}L${x + barW - r},${y1}Q${x + barW},${y1} ${x + barW},${tip}L${x + barW},${y0}Z`;
      const bar = svg("path", { class: `bar ${value >= 0 ? "bar-up" : "bar-down"}`, d: path });
      const hit = svg("rect", { class: "bar-hit", x: pad.left + i * band, y: pad.top - 6, width: band, height: plotH + 12 });
      hit.addEventListener("mouseenter", () => { box.classList.add("hovering"); bar.classList.add("is-on"); marketsReadout(row); });
      hit.addEventListener("mouseleave", () => { box.classList.remove("hovering"); bar.classList.remove("is-on"); marketsReadout(null); });
      hit.addEventListener("click", () => openMarket(row.seed));
      root.append(bar, hit);
      // Name the two ends of the spread; the rest are read by pointing.
      if (rows.length > 1 && (i === 0 || i === rows.length - 1)) {
        const label = svg("text", { class: "label", x: x + barW / 2, y: value >= 0 ? y1 - 5 : y1 + 13, "text-anchor": "middle" });
        label.textContent = sign(roundTo(value, 1)) + Math.abs(value).toFixed(1) + "%";
        root.insertBefore(label, hit);
      }
    });
    box.replaceChildren(root);
  }

  // ------------------------------------------------------------ starting up

  function init() {
    L.ready = true;
    createEditor();
    renderList();
    select(store.current, false);
    startLab();

    $("#lab-seed").value = store.seed || randomSeed();
    $("#lab-days").value = String(PERIODS[store.days] ? store.days : 252);
    $("#lab-cash").value = String(store.cash);
    note(NOTE);
    renderLog($("#lab-log"), [], "What your bot prints appears here after a test.", false);

    $("#script-new").addEventListener("click", () => {
      flush();
      const script = { id: "bot:" + Date.now().toString(36), name: uniqueName("My bot"), source: BLANK };
      store.scripts.unshift(script);
      save();
      select(script.id, true);
    });
    $("#script-name").addEventListener("input", () => {
      const script = mine(store.current);
      const name = $("#script-name").value.trim();
      if (!script || !name) return;
      script.name = name;
      save();
      renderList();
      P.fillBotPick();
    });
    $("#script-name").addEventListener("blur", () => {
      const script = mine(store.current);
      if (script) $("#script-name").value = script.name;
    });
    const remove = $("#script-delete");
    remove.addEventListener("click", () => {
      if (remove.textContent === "Delete") {
        remove.textContent = "Delete for good?";
        setTimeout(() => { remove.textContent = "Delete"; }, 3500);
        return;
      }
      clearTimeout(L.saveTimer);
      L.loaded = null;
      store.scripts = store.scripts.filter((script) => script.id !== store.current);
      store.current = store.scripts.length ? store.scripts[0].id : "example:trend_follower";
      save();
      select(store.current, false);
    });
    $("#editor-error").addEventListener("click", goToFault);

    $("#lab-form").addEventListener("submit", (event) => { event.preventDefault(); runTest(); });
    $("#lab-seed-new").addEventListener("click", () => { $("#lab-seed").value = randomSeed(); });
    $("#lab-many").addEventListener("click", runMarkets);
    $("#lab-live").addEventListener("click", runLive);
    for (const tab of $$("#lab-tabs button")) tab.addEventListener("click", () => openTab(tab.dataset.tab));

    let pending = 0;
    new ResizeObserver(() => {
      cancelAnimationFrame(pending);
      pending = requestAnimationFrame(drawMarketsChart);
    }).observe($("#markets-chart"));
    window.addEventListener("beforeunload", flush);
  }

  // What the game's Bot tab needs to know about the visitor's scripts.
  P.scripts = {
    list: () => [
      ...store.scripts.map((script) => ({ id: script.id, name: script.name, group: "My bots" })),
      ...EXAMPLES.map((example) => ({ id: "example:" + example.id, name: example.name, group: "Examples" })),
    ],
    current: () => store.current,
    async load(id) {
      if (id === L.loaded) { flush(); return { name: currentName(), source: getCode() }; }
      const script = mine(id);
      if (script) return { name: script.name, source: script.source };
      const example = exampleOf(id);
      if (!example) return null;
      try { return { name: example.name, source: await loadExample(example.id) }; }
      catch (error) { toast("That example could not be loaded. Check your internet connection."); return null; }
    },
    open(id) {
      if (L.ready) select(id, false);
      else if (mine(id) || exampleOf(id)) { store.current = id; save(); }
    },
  };

  P.onTheme(restyle);
  P.onView((view) => {
    if (view !== "bots") { if (L.ready) flush(); return; }
    if (!L.ready) init();
    if (L.cm) L.cm.refresh();
    drawEquity();
    drawStock();
    drawMarketsChart();
  });
})();
