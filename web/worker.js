/* Runs the Python market engine in the background, so the page stays smooth.

   The page sends {id, cmd, args}; this replies {id, ok, result | error}.
   Progress while loading is sent as {type: "status", text}.

   The page starts two of these: one holds the game, the other tests bots
   (messages marked lab: true).  A bot test reports how far it has got as
   {type: "progress", id, done, total}. */

const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.29.5/full/";
const ENGINE = ["__init__.py", "__main__.py", "companies.py", "headlines.py", "engine.py",
  "broker.py", "metrics.py", "presets.py", "bots.py"];
const GLUE = ["bridge.py", "lab.py"];

importScripts(PYODIDE + "pyodide.js");

let bridge = null;
let lab = null;

function status(text) {
  postMessage({ type: "status", text });
}

async function fetchText(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`Could not load ${url} (${response.status})`);
  return response.text();
}

async function boot() {
  status("Starting Python…");
  const py = await loadPyodide({ indexURL: PYODIDE });
  status("Loading the maths library…");
  await py.loadPackage("numpy");
  status("Loading the market engine…");
  py.FS.mkdirTree("/app/marketsim");
  await Promise.all([
    ...ENGINE.map(async (name) => {
      py.FS.writeFile("/app/marketsim/" + name, await fetchText("../marketsim/" + name));
    }),
    ...GLUE.map(async (name) => {
      py.FS.writeFile("/app/" + name, await fetchText(name));
    }),
  ]);
  py.runPython("import sys; sys.path.insert(0, '/app')");
  bridge = py.pyimport("bridge");
  lab = py.pyimport("lab");
}

const ready = boot();

onmessage = async (event) => {
  const { id, cmd, args } = event.data;
  try {
    await ready;
    let text;
    if (event.data.lab) {
      const progress = (done, total) => postMessage({ type: "progress", id, done, total });
      text = lab.call(cmd, JSON.stringify(args || {}), progress);
    } else {
      if (cmd === "start") {
        status(args.saved ? "Bringing back your game…" : "Simulating a year of market history…");
      }
      text = bridge.call(cmd, JSON.stringify(args || {}));
    }
    postMessage({ id, ok: true, result: JSON.parse(text) });
  } catch (error) {
    postMessage({ id, ok: false, error: String((error && error.message) || error) });
  }
};
