"""Serve the playground on this computer.

    python tools/serve.py            # then open http://localhost:8911/web/
    python tools/serve.py --open     # and open it in the browser for you
    python tools/serve.py 9000       # on another port

It serves the whole folder, because the page loads the Python engine from
marketsim/.  Only this computer can reach it.
"""

from __future__ import annotations

import functools
import http.server
import os
import pathlib
import sys
import urllib.request
import webbrowser

ROOT = pathlib.Path(__file__).resolve().parent.parent


class Handler(http.server.SimpleHTTPRequestHandler):
    # Set these by hand: on Windows the built-in lookup can report JavaScript
    # as plain text, and browsers then refuse to run it.
    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".js": "text/javascript",
        ".css": "text/css",
        ".html": "text/html",
        ".json": "application/json",
        ".py": "text/plain",
        ".svg": "image/svg+xml",
    }

    def do_GET(self):
        if self.path in ("/", ""):
            self.send_response(302)
            self.send_header("Location", "/web/")
            self.end_headers()
            return
        super().do_GET()

    def end_headers(self):
        # Always serve the latest files while developing.
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


class Server(http.server.ThreadingHTTPServer):
    # On Windows the usual "reuse the address" setting lets two programs
    # listen on one port at once, and the browser then reaches either.
    allow_reuse_address = os.name != "nt"


def already_serving(port: int) -> bool:
    """Whether a copy of the playground is already answering on this port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/web/index.html", timeout=2) as reply:
            return b"Market Playground" in reply.read(4000)
    except (OSError, ValueError):
        return False


def main() -> None:
    args = [arg for arg in sys.argv[1:] if arg != "--open"]
    show = "--open" in sys.argv[1:]
    wanted = int(args[0] if args else os.environ.get("PORT", 8911))
    handler = functools.partial(Handler, directory=str(ROOT))
    server = None
    # With no port asked for, move on to the next one if this one is taken.
    for port in ([wanted] if args else range(wanted, wanted + 20)):
        try:
            server = Server(("127.0.0.1", port), handler)
            break
        except OSError:
            if already_serving(port):
                # Saved games belong to the address, so use the one already open.
                address = f"http://localhost:{port}/web/"
                print(f"Market Playground is already running: {address}")
                if show:
                    webbrowser.open(address)
                return
    if server is None:
        raise SystemExit(f"Port {wanted} is in use. Try: python tools/serve.py {wanted + 100}")
    address = f"http://localhost:{port}/web/"
    print(f"Market Playground: {address}   (Ctrl+C to stop)")
    if show:
        webbrowser.open(address)
    with server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")


if __name__ == "__main__":
    main()
