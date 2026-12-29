"""Record the video tutorials for the playground.

    python tools/make_tutorial.py                  # both videos, voice and captions
    python tools/make_tutorial.py --film bots      # only one: trading or bots
    python tools/make_tutorial.py --no-voice       # captions only
    python tools/make_tutorial.py --rehearse       # check the scenes, make no video

This opens the real playground in a hidden browser window and works through
the scenes further down this file: pointing, clicking and typing the way a
person would, while the screen is recorded.  The pointer, the highlights and
the captions are then drawn onto the recording, and a spoken track is added.

Because each walkthrough is a script, a video can simply be made again
whenever the screen changes: edit the scenes and re-run.

The results are in docs/tutorial (1920 x 1080):
  trading-tutorial.mp4   finding your way around, and trading by hand
  bots-tutorial.mp4      writing a trading bot and testing it honestly

Needs Microsoft Edge or Google Chrome, ffmpeg, and
`pip install websockets pillow`.  The voice is the one built into Windows;
elsewhere the video has captions only.
"""

from __future__ import annotations

import argparse
import array
import asyncio
import base64
import functools
import http.server
import json
import math
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import wave

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
from serve import Handler  # noqa: E402
from marketsim import ENGINE_VERSION  # noqa: E402

FOLDER = ROOT / "docs" / "tutorial"
VIDEO_W, VIDEO_H = 1920, 1080
ZOOM = 1.2                         # the page is shown 20% larger, so it reads well on video
VIEW_W, VIEW_H = round(VIDEO_W / ZOOM), round(VIDEO_H / ZOOM)     # what the page sees
CAPTION_H = 72                     # height of the strip under the app, in page units
FPS = 30
SAMPLE_RATE = 44100
VOICE = "Microsoft Zira Desktop"
BLUE = (106, 171, 241)

# The market the tutorials play.  In market 25 Searchlight Media climbs
# through the first week, so buying, waiting and selling at a chosen price all
# show clearly.  A month in, Keystone Bank's earnings report beats forecasts
# and its price jumps at the open; ten trading days later it pays a dividend.
# (When each company reports is the same in every market: Keystone always
# reports on the 21st trading day.  What it reports is not.)
# The market behind a number changes whenever the engine does
# (marketsim.ENGINE_VERSION), and then markets that tell these stories have
# to be chosen again.
SEED, STOCK, REPORTER = 25, "SRCH", "KSTN"
# The market the bot is tested on.  Over its year the index loses a third and
# the trend follower, which steps aside when prices fall, loses almost nothing.
LAB_SEED = 103
SAVE_KEY, UI_KEY = "marketPlayground.save.v1", "marketPlayground.ui.v1"
BOTS_KEY = "marketPlayground.bots.v1"
SAVE_VERSION = 2                   # the page's save format (web/bridge.py)

BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]
FONTS = [r"C:\Windows\Fonts\seguisb.ttf", r"C:\Windows\Fonts\segoeui.ttf",
         "/System/Library/Fonts/Helvetica.ttc",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]


def ease(t: float) -> float:
    return t * t * (3 - 2 * t)


# --------------------------------------------------------------- the browser

class Browser:
    """A small client for the browser's remote-control connection."""

    def __init__(self, socket):
        self.socket = socket
        self.on_event = None
        self._count = 0
        self._waiting: dict = {}

    async def listen(self):
        async for raw in self.socket:
            message = json.loads(raw)
            if "id" in message:
                future = self._waiting.pop(message["id"], None)
                if future is None or future.done():
                    continue
                if "error" in message:
                    future.set_exception(RuntimeError(message["error"].get("message", "browser error")))
                else:
                    future.set_result(message.get("result", {}))
            elif self.on_event:
                self.on_event(message["method"], message.get("params", {}))

    async def send(self, method: str, **params) -> dict:
        self._count += 1
        future = asyncio.get_running_loop().create_future()
        self._waiting[self._count] = future
        await self.socket.send(json.dumps({"id": self._count, "method": method, "params": params}))
        return await future

    def post(self, method: str, **params) -> None:
        """Send without waiting for the answer."""
        asyncio.ensure_future(self.send(method, **params))

    async def js(self, expression: str):
        reply = await self.send("Runtime.evaluate", expression=expression,
                                returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in reply:
            detail = reply["exceptionDetails"]
            text = detail.get("exception", {}).get("description") or detail.get("text")
            raise RuntimeError(f"page script failed: {text}\n  in: {expression[:200]}")
        return reply["result"].get("value")


def find_program(name: str, places: list[str]) -> str:
    found = shutil.which(name)
    if found:
        return found
    for place in places:
        if pathlib.Path(place).exists():
            return place
    raise SystemExit(f"Could not find {name}. Looked in: {', '.join(places)}")


def open_browser(profile: pathlib.Path):
    # A fresh, throwaway browser profile whose pages open zoomed in.  Recording
    # happens at the window's own size, so zooming is what makes it sharp.
    settings = profile / "Default" / "Preferences"
    settings.parent.mkdir(parents=True)
    level = math.log(ZOOM) / math.log(1.2)
    settings.write_text(json.dumps({"partition": {"default_zoom_level": {"x": level}}}))

    program = find_program("msedge", BROWSERS)
    process = subprocess.Popen(
        [program, "--headless=new", "--remote-debugging-port=0", "--remote-allow-origins=*",
         f"--user-data-dir={profile}", f"--window-size={VIDEO_W},{VIDEO_H}", "--hide-scrollbars",
         "--mute-audio", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
         "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    port_file = profile / "DevToolsActivePort"
    for _ in range(300):
        if port_file.exists() and port_file.read_text().strip():
            break
        time.sleep(0.1)
    else:
        process.kill()
        raise SystemExit("The browser did not start.")
    port = int(port_file.read_text().split()[0])
    for _ in range(100):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list") as reply:
            pages = [t for t in json.load(reply) if t.get("type") == "page"]
        if pages:
            return process, pages[0]["webSocketDebuggerUrl"]
        time.sleep(0.1)
    process.kill()
    raise SystemExit("The browser opened no page.")


class QuietHandler(Handler):
    def log_message(self, *args):
        pass


def serve_site() -> tuple[http.server.ThreadingHTTPServer, int]:
    handler = functools.partial(QuietHandler, directory=str(ROOT))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


# ------------------------------------------------------------- the recording

class Recorder:
    """Keeps the pictures the browser sends, with the moment each arrived."""

    def __init__(self, folder: pathlib.Path):
        self.folder = folder
        self.frames: list[tuple[float, str]] = []
        self.started = None
        self._held = None
        self._rate, self._clock, self._seen = 1.0, 0.0, 0.0

    def now(self) -> float:
        """Seconds into the video."""
        if self.started is None:
            return 0.0
        real = time.monotonic()
        self._clock += (real - self._seen) * self._rate
        self._seen = real
        return self._clock

    def speed(self, rate: float) -> None:
        """How fast the video's clock runs against the real one.  At 1/10, a
        minute of waiting takes six seconds of video."""
        self.now()
        self._rate = rate

    def frame(self, data: bytes) -> None:
        if self.started is None:
            self.started = self._seen = time.monotonic()
        moment = self.now()
        if self.frames and moment - self.frames[-1][0] < 1 / FPS:
            self._held = data            # too soon after the last one: keep only the newest
        else:
            self._write(moment, data)

    def flush(self) -> None:
        """Write a picture that was held back, once there is room for it."""
        if self._held is not None and self.now() - self.frames[-1][0] >= 1 / FPS:
            self._write(self.frames[-1][0] + 1 / FPS, self._held)

    def _write(self, moment: float, data: bytes) -> None:
        name = f"f{len(self.frames):06d}.jpg"
        (self.folder / name).write_bytes(data)
        self.frames.append((moment, name))
        self._held = None


class Track:
    """What is drawn over the recording afterwards, and when."""

    def __init__(self, pointer: tuple[float, float]):
        self.start = pointer
        self.moves: list = []       # (from time, to time, x0, y0, x1, y1)
        self.clicks: list = []      # (time, x, y)
        self.spots: list = []       # (time, box or None)
        self.captions: list = []    # (time, words)


# ------------------------------------------------------------------ the voice

SPEAK = r"""
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
try { $voice.SelectVoice('%(voice)s') } catch { }
$format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(%(rate)d, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$lines = Get-Content -Raw -Encoding UTF8 '%(lines)s' | ConvertFrom-Json
$i = 0
foreach ($line in $lines) {
  $voice.SetOutputToWaveFile((Join-Path '%(folder)s' ('say{0:d2}.wav' -f $i)), $format)
  $voice.Speak($line)
  $i++
}
$voice.SetOutputToNull()
$voice.Dispose()
"""


def record_voice(lines: list[str], folder: pathlib.Path) -> list[array.array] | None:
    """Speak each line into its own sound clip.  None if this computer cannot."""
    if sys.platform != "win32" or not shutil.which("powershell"):
        return None
    source = folder / "lines.json"
    source.write_text(json.dumps(lines), encoding="utf-8")
    script = SPEAK % {"voice": VOICE, "rate": SAMPLE_RATE, "lines": source, "folder": folder}
    encoded = base64.b64encode(script.encode("utf-16-le")).decode()
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                          text=True, capture_output=True)
    clips = []
    for i in range(len(lines)):
        path = folder / f"say{i:02d}.wav"
        if not path.exists():
            print("  no voice available, making a captions-only video.", done.stderr.strip()[:200])
            return None
        with wave.open(str(path), "rb") as clip:
            samples = array.array("h")
            samples.frombytes(clip.readframes(clip.getnframes()))
        clips.append(samples)
    return clips


def reading_time(text: str) -> float:
    return max(3.5, len(text.split()) / 2.6)


def mix_voice(clips, starts: list[float], length: float, path: pathlib.Path) -> None:
    track = array.array("h", bytes(2 * int(length * SAMPLE_RATE)))
    for clip, start in zip(clips, starts):
        first = int(start * SAMPLE_RATE)
        piece = clip[: max(0, len(track) - first)]
        track[first:first + len(piece)] = piece
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(track.tobytes())


# --------------------------------------------------------------- the director

class Director:
    """Moves the pointer, clicks, types and waits, the way a person would."""

    def __init__(self, browser: Browser, recorder: Recorder, track: Track):
        self.browser = browser
        self.recorder = recorder
        self.track = track
        self.mouse = track.start

    async def box(self, target: str, scroll: bool = True) -> list[float]:
        """Where something is on screen: left, top, width, height.

        `target` is a CSS selector, or "js:" followed by script that finds it."""
        finder = target[3:] if target.startswith("js:") else f"document.querySelector({json.dumps(target)})"
        found = await self.browser.js(
            f"(() => {{ const el = {finder}; if (!el) return null;"
            f" if ({json.dumps(scroll)}) el.scrollIntoView({{block: 'nearest', inline: 'nearest'}});"
            " const r = el.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; })()")
        if found is None:
            raise RuntimeError(f"nothing on the page matches {target}")
        return found

    async def glide(self, x: float, y: float, seconds: float = 0.7) -> None:
        x0, y0 = self.mouse
        began = self.recorder.now()
        self.track.moves.append((began, began + seconds, x0, y0, x, y))
        while True:
            t = min(1.0, (self.recorder.now() - began) / seconds)
            await self.browser.send("Input.dispatchMouseEvent", type="mouseMoved",
                                    x=x0 + (x - x0) * ease(t), y=y0 + (y - y0) * ease(t))
            if t >= 1:
                break
            await asyncio.sleep(0.01)
        self.mouse = (x, y)

    async def point_at(self, target: str, seconds: float = 0.7, at=None, scroll: bool = True) -> None:
        left, top, width, height = await self.box(target, scroll)
        if at is None:
            # On a button, rest the tip low and right of centre, so the arrow doesn't hide the label.
            at = (0.5, 0.5) if height > 48 else (min(0.9, 0.5 + 16 / max(width, 1)), 0.78)
        await self.glide(left + width * at[0], top + height * at[1], seconds)

    async def press(self, really: bool = True) -> None:
        x, y = self.mouse
        self.track.clicks.append((self.recorder.now(), x, y))
        if really:
            for kind in ("mousePressed", "mouseReleased"):
                await self.browser.send("Input.dispatchMouseEvent", type=kind, x=x, y=y,
                                        button="left", clickCount=1)

    async def click(self, target: str, seconds: float = 0.7, after: float = 0.4) -> None:
        await self.point_at(target, seconds)
        await asyncio.sleep(0.12)
        await self.press()
        await asyncio.sleep(after)

    async def type_into(self, selector: str, text: str) -> None:
        await self.click(selector, after=0.15)
        await self.browser.js(f"document.querySelector({json.dumps(selector)}).select()")
        for letter in text:
            await self.browser.send("Input.insertText", text=letter)
            await asyncio.sleep(0.11)
        await asyncio.sleep(0.4)

    async def choose(self, selector: str, value: str) -> None:
        """Pick from a drop-down.  (Its menu is drawn by the system, outside the page.)"""
        await self.point_at(selector)
        await self.press(really=False)
        await asyncio.sleep(0.25)
        await self.browser.js(
            f"(() => {{ const el = document.querySelector({json.dumps(selector)});"
            f" el.value = {json.dumps(value)};"
            " el.dispatchEvent(new Event('change', {bubbles: true})); })()")
        await asyncio.sleep(0.5)

    async def seek(self, target: str, start: tuple, end: tuple, until: str,
                   step: float = 3.0, speed: float = 90.0) -> bool:
        """Go to one point in something and move slowly towards another (each
        given as fractions of its width and height) until the script `until`
        is true.  Returns whether it became true.

        The pointer advances a few pixels at a time, less than half a candle,
        and looks after every step: so however slowly the page answers, nothing
        on the way is skipped."""
        left, top, width, height = await self.box(target)
        await self.glide(left + width * start[0], top + height * start[1], 0.8)
        x0, y0 = self.mouse
        x1, y1 = left + width * end[0], top + height * end[1]
        distance = math.hypot(x1 - x0, y1 - y0)
        steps = max(1, math.ceil(distance / step))
        x, y, found = x0, y0, False
        for n in range(1, steps + 1):
            began = self.recorder.now()
            was, (x, y) = (x, y), (x0 + (x1 - x0) * n / steps, y0 + (y1 - y0) * n / steps)
            await self.browser.send("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
            found = bool(await self.browser.js(f"Boolean({until})"))
            wait = distance / steps / speed - (self.recorder.now() - began)
            if wait > 0 and not found:
                await asyncio.sleep(wait)
            # Recorded step by step, so the drawn pointer stays on the real one.
            self.track.moves.append((began, self.recorder.now(), was[0], was[1], x, y))
            if found:
                break
        self.mouse = (x, y)
        return found

    async def answer_time(self) -> float:
        """Roughly how long the page takes to follow the pointer, in milliseconds."""
        x, y = self.mouse
        began = time.monotonic()
        for _ in range(3):
            await self.browser.send("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
            await self.browser.js("1")
        return (time.monotonic() - began) / 3 * 1000

    async def spotlight(self, target: str, pad: int = 6, scroll: bool = True) -> None:
        left, top, width, height = await self.box(target, scroll)
        floor = VIEW_H - CAPTION_H - pad - 4             # never reach under the caption
        height = min(height, floor - top)
        self.track.spots.append((self.recorder.now(), (left - pad, top - pad, width + 2 * pad, height + 2 * pad)))
        await asyncio.sleep(0.45)

    async def lights_up(self) -> None:
        self.track.spots.append((self.recorder.now(), None))
        await asyncio.sleep(0.35)

    async def hold(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    async def until(self, condition: str, timeout: float = 45) -> None:
        deadline = time.monotonic() + timeout
        while not await self.browser.js(f"Boolean({condition})"):
            if time.monotonic() > deadline:
                raise RuntimeError(f"gave up waiting for: {condition}")
            await asyncio.sleep(0.05)

    async def play_until(self, condition: str, timeout: float = 45, linger: float = 0.0) -> None:
        await self.click("#play")
        await self.until(condition, timeout)
        await self.hold(linger)
        await self.click("#play", seconds=0.2)

    async def text(self, selector: str) -> str:
        return await self.browser.js(f"document.querySelector({json.dumps(selector)}).textContent")

    async def value(self, script: str):
        """What a piece of script in the page works out to."""
        return await self.browser.js(script)

    async def edit_code(self, line: str, old: str, new: str) -> None:
        """In the bot editor, on the first line that starts with `line`,
        select `old` and type `new` over it."""
        editor = "document.querySelector('.CodeMirror').CodeMirror"
        found = await self.browser.js(f"""(() => {{
            const cm = {editor}, lines = cm.getValue().split("\\n");
            const at = lines.findIndex((text) => text.trimStart().startsWith({json.dumps(line)}));
            const ch = at < 0 ? -1 : lines[at].indexOf({json.dumps(old)});
            if (ch < 0) return null;
            cm.scrollIntoView({{ line: at, ch }}, 80);
            const a = cm.charCoords({{ line: at, ch }}, "window");
            const b = cm.charCoords({{ line: at, ch: ch + {len(old)} }}, "window");
            return [at, ch, (a.left + b.left) / 2, (a.top + a.bottom) / 2];
        }})()""")
        if not found:
            raise RuntimeError(f"the bot's code has no line starting {line!r} with {old!r} in it")
        at, ch, x, y = found
        await self.glide(x, y, 0.9)
        await asyncio.sleep(0.15)
        await self.press(really=False)
        await self.browser.js(f"(() => {{ const cm = {editor}; cm.focus(); cm.setSelection("
                              f"{{ line: {at}, ch: {ch} }}, {{ line: {at}, ch: {ch + len(old)} }}); }})()")
        await asyncio.sleep(0.8)
        for letter in new:
            await self.browser.js(f"{editor}.replaceSelection({json.dumps(letter)})")
            await asyncio.sleep(0.16)
        await asyncio.sleep(0.6)

    async def run(self, script: str) -> None:
        await self.browser.js(script)


# ------------------------------------------------------------------ the scenes
# Each scene is a caption (also spoken) and what happens while it is shown.

class Film:
    def __init__(self, file: str, first_visit: bool):
        self.file = file                  # the video's name in docs/tutorial
        self.first_visit = first_visit    # whether the page opens with its welcome
        self.scenes: list = []


FILMS = {
    "trading": Film("trading-tutorial.mp4", first_visit=True),
    "bots": Film("bots-tutorial.mp4", first_visit=False),
}


def scene(film: str, caption: str, say: str | None = None):
    def register(actions):
        FILMS[film].scenes.append((caption, say or caption, actions))
        return actions
    return register


def row(ticker: str) -> str:
    return ("js:[...document.querySelectorAll('.wl-row')].find(r => "
            f"r.querySelector('.wl-ticker span').textContent === {json.dumps(ticker)})")


async def jump_a_week(d: "Director", after: float = 0.8) -> None:
    await d.click("#next-week")
    await d.hold(0.3)
    await d.until("!document.querySelector('#next-week').disabled")
    await d.hold(after)


CLOCK = "document.querySelector('#clock-time').textContent"
# The plot itself, without the price scale beside it or the dates under it.
PLOT = ("js:[...document.querySelectorAll('#chart td')].find(td => "
        "{ const r = td.getBoundingClientRect(); return r.width > 300 && r.height > 150; })")
# The note the chart shows when the pointer is on a candle with an N, an E or a D.
NOTE = "document.querySelector('#chart-note')"
ABOUT_PROFITS = "/profit forecasts|profit in line/.test"      # how every earnings headline reads
ABOUT_A_DIVIDEND = "/pays a dividend/.test"
NEWS_NOTE = (f"!{NOTE}.hidden && !{ABOUT_PROFITS}({NOTE}.textContent)"
             f" && !{ABOUT_A_DIVIDEND}({NOTE}.textContent)")
REPORT_NOTE = f"!{NOTE}.hidden && {ABOUT_PROFITS}({NOTE}.textContent)"
DIVIDEND_NOTE = f"!{NOTE}.hidden && {ABOUT_A_DIVIDEND}({NOTE}.textContent)"
CLOSED = "document.querySelector('#clock-status').textContent.includes('closed')"
OWNS_SHARES = "document.querySelector('#rows-positions tr:not(.empty)')"
OWNS_NOTHING = "document.querySelector('#rows-positions tr.empty')"
ABOUT_DIVIDEND = ("js:[...document.querySelectorAll('#about > div')].find(n => "
                  "n.querySelector('dt') && n.querySelector('dt').textContent === 'Dividend')")
NEXT_DIVIDEND = ("js:(() => { const dt = [...document.querySelectorAll('#view-trade .bottom dt')].find(n => "
                 "n.textContent === 'Next dividend' && n.offsetParent); return dt && dt.parentElement; })()")


# -------------------------------------------------------- film one: trading

@scene("trading", "Welcome to Market Playground, a practice stock market. The companies are made up "
       "and so is the money, so you can try anything without risk.")
async def welcome(d: Director):
    await d.hold(5.5)
    await d.click("#help-close", after=0.8)


@scene("trading", "On the left are the fifteen companies you can trade. "
       "Above them is the market index: the average of all fifteen.")
async def the_list(d: Director):
    await d.spotlight(".side-left")
    await d.point_at("js:document.querySelectorAll('.wl-row')[1]", 0.8)
    await d.point_at("js:document.querySelectorAll('.wl-row')[12]", 2.4, scroll=False)
    await d.hold(0.4)
    await d.point_at("js:document.querySelectorAll('.wl-row')[0]", 1.6, scroll=False)


@scene("trading", "The middle shows the price chart for one company. Click any company to see its chart.")
async def the_chart(d: Director):
    await d.spotlight(".chart-panel")
    await d.hold(1.2)
    await d.lights_up()
    await d.click(row("MRDN"), after=1.3)
    await d.click(row("HELX"), after=1.3)
    await d.click(row(STOCK), after=1.0)


@scene("trading", "Each candle covers a slice of time. Teal means the price rose, red means it fell. "
       "Point at a candle to read its exact prices.")
async def candles(d: Director):
    await d.point_at("#chart", 0.9, at=(0.30, 0.45))
    await d.point_at("#chart", 3.2, at=(0.62, 0.38))
    await d.point_at("#chart", 2.4, at=(0.80, 0.50))


@scene("trading", "These buttons change how much time each candle covers, from one minute to one week. "
       "You can also add moving averages to see the trend.")
async def timeframes(d: Director):
    await d.click('#timeframe button[data-tf="1d"]', after=1.6)
    await d.click('.toggle[data-sma="20"]', after=0.6)
    await d.click('.toggle[data-sma="50"]', after=1.8)
    await d.click('#timeframe button[data-tf="5m"]', after=0.8)


@scene("trading", "Time stands still until you press Play. Pick a speed, press Play, and the market day "
       "begins. Press Pause whenever you want to think.")
async def the_clock(d: Director):
    await d.click('#speed button[data-speed="20"]')
    await d.play_until(f"!{CLOSED} && {CLOCK} >= '11:30'")


@scene("trading", "To trade, use the ticket on the right. Type how many shares you want, "
       "or press Half or Max to size the order from your cash.")
async def the_ticket(d: Director):
    await d.spotlight(".ticket")
    await d.type_into("#qty", "100")
    await d.hold(1.0)
    await d.click("#qty-half", after=1.2)


@scene("trading", "Press Buy. Your order fills at the next minute's price. The purchase is marked "
       "on the chart, and the shares appear under Positions.")
async def buying(d: Director):
    await d.lights_up()
    await d.click("#submit", after=1.0)
    await d.click('#speed button[data-speed="5"]')
    await d.play_until(OWNS_SHARES, linger=2.0)
    await d.spotlight(".bottom")
    await d.hold(1.5)


@scene("trading", "In no hurry? Next day jumps to the next closing bell, "
       "and +1 week jumps five trading days ahead.",
       say="In no hurry? Next day jumps to the next closing bell, "
           "and plus one week jumps five trading days ahead.")
async def skipping(d: Director):
    await d.lights_up()
    await d.click("#next-day")
    await d.until(CLOSED)
    await d.hold(1.6)
    await jump_a_week(d, after=1.0)
    await d.click('#timeframe button[data-tf="1h"]', after=1.6)


@scene("trading", "To sell, press Sell beside a position. A limit order lets you name your price: "
       "it only fills if the market gets there.")
async def selling(d: Director):
    await d.click("#rows-positions .btn-link", after=0.9)
    await d.choose("#order-type", "limit")
    price = float((await d.text("#sym-price")).replace(",", ""))
    await d.type_into("#price", f"{price * 1.01:.2f}")
    await d.hold(0.6)
    await d.click("#submit", after=1.2)


@scene("trading", "Waiting orders are listed under Orders, and drawn on the chart as a dashed line. "
       "Let's run the clock until the price reaches ours.")
async def waiting(d: Director):
    await d.click('#tabs button[data-tab="orders"]', after=1.4)
    await d.click('#timeframe button[data-tf="5m"]', after=0.8)
    await d.click('#speed button[data-speed="60"]')
    await d.play_until(OWNS_NOTHING, timeout=60, linger=1.2)
    await d.click('#speed button[data-speed="20"]', after=0.2)


@scene("trading", "Sold. The Activity tab keeps a record of every trade, with its fee "
       "and the profit or loss on each sale.")
async def activity(d: Director):
    await d.click('#tabs button[data-tab="history"]')
    await d.spotlight(".bottom")
    await d.hold(1.5)


@scene("trading", "The Performance tab compares your results with the market index. "
       "Beating the index is the real test.")
async def performance(d: Director):
    await d.lights_up()
    await d.click('#tabs button[data-tab="performance"]', after=0.8)
    await d.spotlight(".bottom")
    await d.point_at("#perf-chart", 1.6, at=(0.7, 0.5))


@scene("trading", "News moves prices. Headlines appear on the right. On the chart, an N marks each one: "
       "point at it to read what happened.")
async def news(d: Director):
    await d.lights_up()
    await d.run("document.querySelector('.news').scrollIntoView({block: 'start', behavior: 'smooth'})")
    await d.hold(0.9)
    await d.spotlight(".news", scroll=False)
    await d.glide(VIEW_W - 160, 330, 0.9)
    await d.hold(2.0)
    await d.lights_up()
    await d.click('#timeframe button[data-tf="1d"]', after=1.2)
    if not await d.seek(PLOT, (0.985, 0.30), (0.35, 0.30), until=NEWS_NOTE):
        raise RuntimeError("no news marker was found on the chart to point at")
    await d.hold(2.6)


@scene("trading", "Some things are known in advance. Coming up lists them: economic announcements, dividends, "
       "and the day each company reports its profits. A small E beside a company means its report is days away.")
async def coming_up(d: Director):
    await d.click('#news-mode button[data-mode="calendar"]', after=0.6)
    await d.spotlight(".news", scroll=False)
    await d.glide(VIEW_W - 170, 300, 0.8)
    await d.hold(4.0)
    await d.lights_up()
    await jump_a_week(d)
    await jump_a_week(d)
    await d.spotlight(row(REPORTER), pad=3)
    await d.point_at(row(REPORTER), 0.9, at=(0.42, 0.62))
    await d.hold(2.2)


@scene("trading", "Four times a year, every company reports its profits. Beat what investors expected and the "
       "price often jumps at the open. Miss, and it can sink. The Company tab keeps the record.")
async def earnings(d: Director):
    await d.lights_up()
    await d.click(row(REPORTER), after=1.0)
    await jump_a_week(d, after=1.0)
    if not await d.seek(PLOT, (0.99, 0.24), (0.80, 0.24), until=REPORT_NOTE):
        raise RuntimeError("the earnings marker was not found on the chart")
    await d.hold(3.0)
    await d.click('#tabs button[data-tab="company"]', after=0.6)
    await d.spotlight(".bottom")
    await d.point_at("#rows-reports tr", 1.2, at=(0.86, 0.55))
    await d.hold(2.4)


@scene("trading", "Some companies hand part of their profit to their owners as a dividend, four times a year. "
       "About shows how much. The Company tab shows when the next one is paid, and the day to own the shares by.")
async def dividends(d: Director):
    await d.lights_up()
    await d.run("document.querySelector('.about').scrollIntoView({block: 'nearest', behavior: 'smooth'})")
    await d.hold(0.9)
    await d.spotlight(ABOUT_DIVIDEND, pad=6)
    await d.point_at(ABOUT_DIVIDEND, 0.9, at=(0.55, 0.62))
    await d.hold(3.4)
    await d.spotlight(NEXT_DIVIDEND, pad=6)
    await d.point_at(NEXT_DIVIDEND, 1.1, at=(0.2, 1.3))        # just under it, so nothing is covered
    await d.hold(4.0)


@scene("trading", "Let's buy a hundred shares and let two weeks pass. The dividend arrives as cash, and a D marks "
       "it on the chart. The share price opens lower by about as much, so it is not free money.")
async def collecting(d: Director):
    await d.lights_up()
    await d.run("document.querySelector('.side-right').scrollTo({top: 0, behavior: 'smooth'})")
    await d.hold(0.7)
    await d.click('#ticket button[data-side="buy"]', after=0.3)
    await d.choose("#order-type", "market")
    await d.type_into("#qty", "100")
    await d.click("#submit", after=1.0)
    await jump_a_week(d)
    await jump_a_week(d, after=3.2)
    if not await d.seek(PLOT, (0.99, 0.24), (0.80, 0.24), until=DIVIDEND_NOTE):
        raise RuntimeError("the dividend marker was not found on the chart")
    await d.hold(3.4)


@scene("trading", "Cash you are not using earns interest at the central bank's rate, shown beside your cash. "
       "The Activity tab lists it month by month, with your trades and your dividends.")
async def interest(d: Director):
    await d.spotlight("js:document.querySelector('#acct-rate').closest('.stat')", pad=8)
    await d.point_at("#acct-cash", 0.9)
    await d.hold(3.2)
    await d.click('#tabs button[data-tab="history"]', after=0.4)
    await d.spotlight(".bottom")
    await d.hold(3.4)


@scene("trading", "The heatmap shows the whole market at a glance, grouped by sector. "
       "Teal is up today, red is down.")
async def heatmap(d: Director):
    await d.lights_up()
    await d.click('#list-mode button[data-mode="heat"]', after=0.6)
    await d.spotlight(".side-left")
    await d.hold(3.0)
    await d.lights_up()
    await d.click('#list-mode button[data-mode="list"]', after=0.5)


@scene("trading", "New game starts over with fresh cash. Every market has a number: reuse it to replay "
       "the same market, or share it so friends can trade it too.")
async def new_game(d: Director):
    await d.click("#new-game", after=0.9)
    await d.run("document.activeElement.blur()")        # no focus ring competing with the highlight
    await d.point_at("#ng-seed", 0.8)
    await d.spotlight("js:document.querySelector('#ng-seed').closest('label')", pad=8)
    await d.hold(4.0)
    await d.lights_up()
    await d.click("#ng-cancel", after=0.5)


@scene("trading", "Your game saves itself in your browser, and works in light or dark. The question mark brings "
       "the welcome back, and Bots at the top is where you teach a program to trade. Now press Play.")
async def goodbye(d: Director):
    await d.click("#theme", after=2.0)
    await d.click("#theme", seconds=0.2, after=1.0)
    await d.point_at("#help", 0.7)
    await d.hold(1.6)
    await d.point_at('#view button[data-view="bots"]', 1.0)
    await d.hold(2.0)
    await d.point_at("#play", 1.0)
    await d.hold(1.0)


# ----------------------------------------------------------- film two: bots

def bot_row(name: str) -> str:
    return ("js:[...document.querySelectorAll('.script-row')].find(r => "
            f"r.querySelector('b').textContent === {json.dumps(name)})")


def code_line(start: str) -> str:
    return ("js:[...document.querySelectorAll('.CodeMirror-line')].find(l => "
            f"l.textContent.trimStart().startsWith({json.dumps(start)}))")


def tile(box: str, label: str) -> str:
    return (f"[...document.querySelectorAll('{box} .tile')].find(t => "
            f"t.querySelector('.label').textContent === {json.dumps(label)})")


TESTED = "document.querySelector('#lab-note').textContent.startsWith('Tested in')"
TESTING = "document.querySelector('#lab-many').disabled"
# "Test on 20 markets" picks its markets at random.  For the video they are
# the same twenty every time, so that what the narrator says stays true.
SAME_MARKETS = """
(() => {
  let a = 2025;
  Math.random = () => {
    a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
})()
"""


async def run_the_test(d: "Director") -> None:
    await d.click("#lab-run", after=0.3)
    await d.until(TESTED, timeout=180)


@scene("bots", "Market Playground can also be traded by a program. A bot is a short Python script that decides "
       "what to buy and what to sell. Click Bots at the top to write one.")
async def to_bots(d: Director):
    await d.hold(3.0)
    await d.click('#view button[data-view="bots"]', after=0.5)
    await d.until("document.querySelector('.CodeMirror') && document.querySelector('.script-row')", timeout=60)
    await d.hold(0.8)


@scene("bots", "On the left are six example bots to read, run and change. "
       "Bots you write yourself are kept above them.")
async def the_bots(d: Director):
    await d.spotlight("#view-bots .side-left")
    await d.point_at(bot_row("Trend follower"), 0.9)
    await d.point_at(bot_row("Opening breakout"), 2.2)
    await d.lights_up()
    await d.click(bot_row("Buy and hold"), after=1.8)
    await d.click(bot_row("Trend follower"), after=1.0)


@scene("bots", "A bot is mostly one function, called on_bar. The market calls it at every close and hands it ctx: "
       "the bot's window on prices, news and its own account. This one owns a stock while its short average "
       "is above its long one.",
       say="A bot is mostly one function, called on bar. The market calls it at every close and hands it "
           "context: the bot's window on prices, news and its own account. This one owns a stock while its "
           "short average is above its long one.")
async def on_bar(d: Director):
    await d.spotlight(".editor-panel")
    await d.point_at(code_line("def on_bar"), 0.9, at=(0.16, 0.7))
    await d.hold(4.5)
    await d.point_at(code_line("rising ="), 1.2, at=(0.38, 0.7))
    await d.hold(4.0)


@scene("bots", "To test it, type a market number, choose how long to trade for, and press Run test. "
       "The bot trades a whole year it has never seen, in a few seconds.")
async def run_test(d: Director):
    await d.spotlight("#lab-form")
    await d.type_into("#lab-seed", str(LAB_SEED))
    await d.point_at("#lab-days", 0.8)
    await d.hold(1.2)
    await d.lights_up()
    await run_the_test(d)
    await d.hold(0.8)


@scene("bots", "The result sets the bot beside the market index: what owning every company and doing nothing "
       "would have made. In this market the index lost a third, and the bot stood aside for most of the fall.")
async def result(d: Director):
    ahead = await d.value(tile("#lab-tiles", "Bot against index") + ".textContent")
    index = await d.value(tile("#lab-tiles", "Market index") + ".textContent")
    print(f"           the test: {' '.join(ahead.split())}; {' '.join(index.split())}")
    if "▲" not in ahead or "▼" not in index:
        raise RuntimeError(f"market {LAB_SEED} no longer tells the story the narrator tells: choose another")
    await d.spotlight("#view-bots .bottom")
    await d.point_at("js:" + tile("#lab-tiles", "Market index"), 1.0, at=(0.5, 0.8))
    await d.hold(2.2)
    await d.point_at("js:" + tile("#lab-tiles", "Bot against index"), 0.9, at=(0.5, 0.8))
    await d.hold(2.2)
    await d.point_at("#lab-chart", 1.6, at=(0.7, 0.55))
    await d.hold(2.0)


@scene("bots", "The Trades tab lists what the bot made in each stock. "
       "Click one to see every buy and sell marked on its chart.")
async def bot_trades(d: Director):
    await d.lights_up()
    await d.click('#lab-tabs button[data-tab="trades"]', after=1.0)
    await d.click("js:document.querySelectorAll('#rows-lab-stocks tr')[2]", after=1.5)
    await d.click("js:document.querySelectorAll('#rows-lab-stocks tr')[4]", after=1.0)
    await d.point_at("#lab-price-chart", 1.6, at=(0.55, 0.45))
    await d.hold(1.5)


@scene("bots", "Change anything in an example and it becomes your own copy. Let's make the short average react "
       "faster, ten days instead of twenty, and test it again on the same market.")
async def change(d: Director):
    await d.hold(1.5)
    await d.edit_code("FAST = 20", "20", "10")
    await d.point_at(bot_row("Trend follower (mine)"), 1.0)
    await d.hold(2.0)
    await run_the_test(d)
    await d.hold(2.5)


@scene("bots", "One good result can be luck. Test on 20 markets tries the bot on twenty it has never seen. "
       "That takes about a minute, so this video skips ahead. Each bar is one market: above the line the bot "
       "beat the index, below it fell behind.",
       say="One good result can be luck. Test on twenty markets tries the bot on twenty it has never seen. "
           "That takes about a minute, so this video skips ahead. Each bar is one market: above the line the "
           "bot beat the index, below it fell behind.")
async def many_markets(d: Director):
    await d.run(SAME_MARKETS)
    await d.click("#lab-many", after=3.0)
    d.recorder.speed(1 / 10)
    await d.until(f"!{TESTING}", timeout=600)
    d.recorder.speed(1)
    await d.hold(0.6)
    await d.spotlight("#view-bots .bottom")
    await d.point_at("#markets-chart", 1.5, at=(0.3, 0.5))
    await d.hold(2.0)


@scene("bots", "Here it fell behind in most of them. The first market was a lucky one for this idea, which mostly "
       "wins when prices are falling. Test on many markets before you believe a result.")
async def the_lesson(d: Director):
    won = await d.value(tile("#markets-tiles", "Beat the index in") + ".querySelector('.tile-value').textContent")
    print(f"           beat the index in {won} markets")
    if int(won.split()[0]) > 8:
        raise RuntimeError("the bot beat the index in too many of the twenty markets for the narration: "
                           "change the number in SAME_MARKETS")
    await d.point_at("js:" + tile("#markets-tiles", "Beat the index in"), 1.0, at=(0.5, 0.8))
    await d.hold(3.5)
    await d.point_at("js:" + tile("#markets-tiles", "On average"), 0.8, at=(0.5, 0.8))
    await d.hold(3.0)


@scene("bots", "If the code has a mistake, the page says what went wrong and on which line. "
       "Fix it, and run the test again.")
async def a_mistake(d: Director):
    await d.lights_up()
    await d.edit_code("if rising and not held", "rising", "risng")
    await d.click("#lab-run", after=0.3)
    await d.until("!document.querySelector('#editor-error').hidden", timeout=120)
    await d.spotlight("#editor-error", pad=6)
    await d.point_at("#editor-error", 0.8, at=(0.3, 0.7))
    await d.hold(3.6)
    await d.lights_up()
    await d.edit_code("if risng and not held", "risng", "rising")
    await d.hold(0.6)


@scene("bots", "The Guide tab lists everything a bot can see and do: prices and averages, your account, orders, "
       "news, earnings and dividends.")
async def the_guide(d: Director):
    await d.click('#lab-tabs button[data-tab="guide"]', after=0.6)
    await d.spotlight("#view-bots .bottom")
    await d.point_at("#lab-guide", 0.9, at=(0.5, 0.45))
    await d.hold(2.0)
    await d.run("document.querySelector('#lab-guide').scrollTo({top: 520, behavior: 'smooth'})")
    await d.hold(3.0)
    await d.run("document.querySelector('#lab-guide').scrollTo({top: 1040, behavior: 'smooth'})")
    await d.hold(2.6)


@scene("bots", "When you trust a bot, Run in my game lets it trade in your own game, next to the orders you "
       "place by hand. Press Play, and the Bot tab shows what it is doing.")
async def in_the_game(d: Director):
    await d.lights_up()
    await d.click("#lab-live", after=0.4)
    await d.until("!document.querySelector('#view-trade').hidden", timeout=60)
    await d.hold(3.0)
    await d.click('#speed button[data-speed="60"]')
    await d.play_until(OWNS_SHARES, timeout=90, linger=3.0)
    await d.spotlight(".bottom")
    await d.hold(2.5)
    await d.click('#tabs button[data-tab="positions"]', after=2.5)


@scene("bots", "That's the bot playground. Start from an example, change one thing, and test it on many markets. "
       "Your bots are saved in this browser.")
async def goodbye_bots(d: Director):
    await d.lights_up()
    await d.click('#view button[data-view="bots"]', after=1.6)
    await d.point_at("#script-new", 1.0)
    await d.hold(2.0)


# -------------------------------------------------------------------- the run

ROOM_FOR_CAPTIONS = f"""
(() => {{
  const style = document.createElement("style");
  style.textContent = ".app {{ height: calc(100dvh - {CAPTION_H}px) !important; }}"
                    + ".toasts {{ bottom: {CAPTION_H + 14}px !important; }}";
  document.head.append(style);
}})()
"""


async def record(args, film: Film, work: pathlib.Path, port: int, socket_url: str):
    import websockets

    scenes = film.scenes
    lines = [say for _, say, _ in scenes]
    clips = None if args.no_voice or args.rehearse else record_voice(lines, work)
    lengths = ([len(c) / SAMPLE_RATE for c in clips] if clips
               else [reading_time(text) for text in lines])
    print(f"  {len(scenes)} scenes, {sum(lengths):.0f} seconds of "
          f"{'speech' if clips else 'reading time'}")

    recorder = Recorder(work)
    track = Track(pointer=(VIEW_W * 0.5, VIEW_H * 0.78))      # starts over an empty part of the screen
    problems: list[str] = []
    async with websockets.connect(socket_url, max_size=None) as socket:
        browser = Browser(socket)
        listening = asyncio.ensure_future(browser.listen())

        def on_event(method, params):
            if method == "Page.screencastFrame":
                recorder.frame(base64.b64decode(params["data"]))
                browser.post("Page.screencastFrameAck", sessionId=params["sessionId"])
            elif method == "Runtime.exceptionThrown":
                detail = params["exceptionDetails"]
                problems.append(detail.get("exception", {}).get("description") or detail.get("text", ""))
        browser.on_event = on_event

        await browser.send("Page.enable")
        await browser.send("Runtime.enable")
        await browser.send("Emulation.setDeviceMetricsOverride", width=VIDEO_W, height=VIDEO_H,
                           deviceScaleFactor=0, mobile=False)
        # Start every recording from the same fresh game, on the same market.
        save = {"v": SAVE_VERSION, "engine": ENGINE_VERSION, "seed": SEED, "cash": 100000,
                "tick": 0, "actions": []}
        looks = {"symbol": "ORBX", "tf": "5m", "speed": 5, "sma": [], "theme": "dark",
                 "list": "list", "news": "news", "view": "trade"}
        if not film.first_visit:
            looks["welcomed"] = True             # no welcome over the screen
        bots = {"scripts": [], "current": "example:trend_follower", "seed": SEED}
        await browser.send("Page.addScriptToEvaluateOnNewDocument", source=(
            f"localStorage.setItem({json.dumps(SAVE_KEY)}, {json.dumps(json.dumps(save))});"
            f"localStorage.setItem({json.dumps(UI_KEY)}, {json.dumps(json.dumps(looks))});"
            f"localStorage.setItem({json.dumps(BOTS_KEY)}, {json.dumps(json.dumps(bots))});"))
        await browser.send("Page.navigate", url=f"http://127.0.0.1:{port}/web/")

        director = Director(browser, recorder, track)
        print("  loading the playground...")
        await director.until("document.querySelector('#loading') && document.querySelector('#loading').hidden"
                             " && !document.querySelector('#app').hidden", timeout=180)
        seen = await browser.js("[innerWidth, innerHeight]")
        if seen != [VIEW_W, VIEW_H]:
            raise SystemExit(f"The page is {seen[0]} x {seen[1]}, not {VIEW_W} x {VIEW_H}: "
                             "this browser ignored the zoom setting.")
        await browser.js(ROOM_FOR_CAPTIONS)
        await asyncio.sleep(0.8)

        async def keep_flushing():
            while True:
                recorder.flush()
                await asyncio.sleep(0.02)
        flushing = asyncio.ensure_future(keep_flushing())

        await browser.send("Page.startScreencast", format="jpeg", quality=90, everyNthFrame=1)
        x, y = director.mouse
        nudge = 0
        while recorder.started is None:          # a still page sends nothing, so stir it
            nudge += 1
            await browser.send("Input.dispatchMouseEvent", type="mouseMoved", x=x + nudge % 2, y=y)
            await asyncio.sleep(0.05)

        starts = []
        try:
            for index, (caption, _, actions) in enumerate(scenes):
                track.captions.append((recorder.now(), caption))
                began = recorder.now() + 0.3
                starts.append(began)
                print(f"  {began:6.1f}s  {actions.__name__:12s} "
                      f"(the page answers in {await director.answer_time():.0f} ms)", flush=True)
                await actions(director)
                rest = began + lengths[index] + 0.6 - recorder.now()
                if rest > 0:
                    await asyncio.sleep(rest)
            await asyncio.sleep(0.8)
        except Exception:
            shot = await browser.send("Page.captureScreenshot", format="png")
            stuck = work / "stuck.png"
            stuck.write_bytes(base64.b64decode(shot["data"]))
            print(f"  the walkthrough got stuck; the screen at that moment is in {stuck}")
            raise
        finally:
            end = recorder.now()
            await browser.send("Page.stopScreencast")
            flushing.cancel()
            browser.post("Browser.close")
            await asyncio.sleep(0.3)
            listening.cancel()

    if problems:
        raise SystemExit("The page reported errors while recording:\n  " + "\n  ".join(problems[:5]))
    return recorder, track, clips, starts, end


# ----------------------------------------------- drawing over the recording

class Painter:
    """Turns the recorded pictures and the track into finished video frames."""

    def __init__(self, recorder: Recorder, track: Track):
        from PIL import Image, ImageDraw, ImageFilter, ImageFont
        self.Image, self.ImageDraw = Image, ImageDraw
        self.recorder, self.track = recorder, track
        self.strip = round(CAPTION_H * ZOOM)
        self.black = Image.new("RGB", (VIDEO_W, VIDEO_H), (0, 0, 0))
        self._base_index, self._base, self._last = -1, None, (None, b"")

        font = None
        for place in FONTS:
            if pathlib.Path(place).exists():
                font = ImageFont.truetype(place, round(21 * ZOOM))
                break
        self.font = font or ImageFont.load_default()
        self.captions = [self._caption(words) for _, words in track.captions]

        # The pointer: drawn large and shrunk, so its edges are smooth.
        size, big = round(26 * ZOOM), 8
        unit = size * big / 24
        outline = [(2, 2), (2, 19.5), (6.9, 15.3), (10.1, 22.2), (13, 20.9), (9.9, 14.1), (16.5, 14.1)]
        points = [(px * unit, py * unit) for px, py in outline]
        arrow = Image.new("RGBA", (size * big, size * big), (0, 0, 0, 0))
        pen = ImageDraw.Draw(arrow)
        pen.polygon(points, fill=(255, 255, 255, 255))
        pen.line(points + points[:2], fill=(17, 17, 17, 255), width=round(1.5 * unit), joint="curve")
        arrow = arrow.resize((size, size), Image.LANCZOS)
        shadow = Image.new("RGBA", (size + 12, size + 12), (0, 0, 0, 0))
        shadow.paste((0, 0, 0, 150), (5, 7), arrow.split()[3])
        shadow = shadow.filter(ImageFilter.GaussianBlur(2.5))
        shadow.alpha_composite(arrow, (4, 4))
        self.pointer = shadow
        self.hot = (4 + 2 * size / 24, 4 + 2 * size / 24)      # where the tip is in that picture

    def _caption(self, words: str):
        """One caption as a picture: centred, on at most two lines."""
        lines, line = [], ""
        for word in words.split():
            longer = f"{line} {word}".strip()
            if line and self.font.getlength(longer) > VIDEO_W - 190:
                lines.append(line)
                line = word
            else:
                line = longer
        lines.append(line)
        picture = self.Image.new("RGB", (VIDEO_W, self.strip), (0, 0, 0))
        pen = self.ImageDraw.Draw(picture)
        step = round(21 * ZOOM * 1.38)
        top = (self.strip - step * len(lines)) / 2 + step / 2
        for i, text in enumerate(lines):
            pen.text((VIDEO_W / 2, top + i * step), text, font=self.font, fill=(255, 255, 255), anchor="mm")
        return picture

    # Where things are at a given moment ------------------------------------

    def pointer_at(self, t: float) -> tuple[float, float]:
        x, y = self.track.start
        for began, ended, x0, y0, x1, y1 in self.track.moves:
            if t < began:
                break
            part = ease(min(1.0, (t - began) / max(ended - began, 1e-6)))
            x, y = x0 + (x1 - x0) * part, y0 + (y1 - y0) * part
        return x, y

    def spot_at(self, t: float):
        """The lit rectangle and how strongly the rest is dimmed (0 to 1)."""
        now, before = None, None
        for when, box in self.track.spots:
            if when > t:
                break
            before, now = now, (when, box)
        if now is None:
            return None
        part = ease(min(1.0, (t - now[0]) / 0.35))
        was = before[1] if before else None
        if now[1] and was:
            return tuple(a + (b - a) * part for a, b in zip(was, now[1])), 1.0
        if now[1]:
            return now[1], part
        if was and part < 1:
            return was, 1 - part
        return None

    def caption_at(self, t: float) -> tuple[int, float]:
        """Which caption shows, and how visible it is while one fades into the next."""
        index = 0
        for i, (when, _) in enumerate(self.track.captions):
            if when <= t:
                index = i
        since = t - self.track.captions[index][0]
        if index == 0 or since >= 0.4:
            return index, 1.0
        if since < 0.2:
            return index - 1, 1 - since / 0.2
        return index, (since - 0.2) / 0.2

    def base_at(self, t: float):
        frames = self.recorder.frames
        index = max(self._base_index, 0)
        while index + 1 < len(frames) and frames[index + 1][0] <= t:
            index += 1
        if index != self._base_index:
            picture = self.Image.open(self.recorder.folder / frames[index][1]).convert("RGB")
            if picture.size != (VIDEO_W, VIDEO_H):
                picture = picture.resize((VIDEO_W, VIDEO_H), self.Image.LANCZOS)
            self._base_index, self._base = index, picture
        return self._base

    # One finished frame -----------------------------------------------------

    def frame(self, t: float) -> bytes:
        base = self.base_at(t)
        spot = self.spot_at(t)
        caption = self.caption_at(t)
        px, py = self.pointer_at(t)
        rings = [(x, y, (t - when) / 0.5) for when, x, y in self.track.clicks if 0 <= t - when < 0.5]
        state = (self._base_index, spot, caption, round(px * ZOOM), round(py * ZOOM), tuple(rings))
        if state == self._last[0]:
            return self._last[1]                      # nothing moved: the same picture again

        picture = base.copy()
        if spot:
            (left, top, width, height), strength = spot
            box = [round(v * ZOOM) for v in (left, top, left + width, top + height)]
            shade = self.Image.new("L", picture.size, round(140 * strength))
            self.ImageDraw.Draw(shade).rounded_rectangle(box, radius=14, fill=0)
            picture.paste(self.black, (0, 0), shade)
            self.ImageDraw.Draw(picture, "RGBA").rounded_rectangle(
                box, radius=14, outline=BLUE + (round(255 * strength),), width=3)

        words, visible = self.captions[caption[0]], caption[1]
        if visible < 1:
            words = self.Image.blend(self.black.crop((0, 0, VIDEO_W, self.strip)), words, visible)
        picture.paste(words, (0, VIDEO_H - self.strip))

        pen = self.ImageDraw.Draw(picture, "RGBA")
        for x, y, part in rings:
            radius = (8 + 26 * part) * ZOOM
            cx, cy = x * ZOOM, y * ZOOM
            pen.ellipse([cx - radius, cy - radius, cx + radius, cy + radius],
                        outline=BLUE + (round(255 * (1 - part)),), width=3)
        picture.paste(self.pointer, (round(px * ZOOM - self.hot[0]), round(py * ZOOM - self.hot[1])),
                      self.pointer)
        data = picture.tobytes()
        self._last = (state, data)
        return data


def assemble(recorder: Recorder, track: Track, clips, starts, end: float, work: pathlib.Path,
             output: pathlib.Path) -> None:
    ffmpeg = find_program("ffmpeg", [r"C:\ffmpeg\ffmpeg.exe", r"C:\ffmpeg\bin\ffmpeg.exe"])
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
               "-s", f"{VIDEO_W}x{VIDEO_H}", "-r", str(FPS), "-i", "-"]
    if clips:
        sound = work / "voice.wav"
        mix_voice(clips, starts, end, sound)
        command += ["-i", str(sound), "-c:a", "aac", "-b:a", "128k"]
    command += ["-vf", "format=yuv420p", "-c:v", "libx264", "-preset", "medium", "-crf", "22",
                "-movflags", "+faststart", str(output)]
    painter = Painter(recorder, track)
    encoder = subprocess.Popen(command, stdin=subprocess.PIPE)
    try:
        for number in range(int(end * FPS)):
            encoder.stdin.write(painter.frame(number / FPS))
    finally:
        encoder.stdin.close()
        if encoder.wait() != 0:
            raise SystemExit("ffmpeg could not write the video.")


def make(name: str, args) -> None:
    film = FILMS[name]
    output = FOLDER / film.file
    work = pathlib.Path(tempfile.mkdtemp(prefix=f"playground-{name}-"))
    server, port = serve_site()
    process, socket_url = open_browser(work / "browser")
    keep = args.keep
    try:
        print(f"Recording the {name} tutorial")
        recorder, track, clips, starts, end = asyncio.run(record(args, film, work, port, socket_url))
        if args.rehearse:
            print(f"Rehearsal done: {len(recorder.frames)} pictures over {end:.0f} seconds. No video was made.")
            return
        print(f"  {len(recorder.frames)} pictures over {end:.0f} seconds; drawing the pointer and captions...")
        assemble(recorder, track, clips, starts, end, work, output)
        print(f"Done: {output}  ({output.stat().st_size / 1e6:.1f} MB, {end:.0f} seconds)")
    except BaseException:
        keep = True                              # leave the pictures for a look at what went wrong
        raise
    finally:
        server.shutdown()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
        if keep:
            print(f"  working files kept in {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Record the video tutorials.")
    parser.add_argument("--film", choices=[*FILMS, "all"], default="all", help="which video to make")
    parser.add_argument("--no-voice", action="store_true", help="captions only, no spoken narration")
    parser.add_argument("--keep", action="store_true", help="keep the working folder with every picture")
    parser.add_argument("--rehearse", action="store_true",
                        help="work through the scenes to check them, without making a video")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):      # a console that cannot show an arrow prints "?" instead
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    for name in (FILMS if args.film == "all" else [args.film]):
        make(name, args)


if __name__ == "__main__":
    main()
