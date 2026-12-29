#!/bin/sh
# Starts Market Playground on this computer and opens it in your browser.
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then
    exec python3 tools/serve.py --open
elif command -v python >/dev/null 2>&1; then
    exec python tools/serve.py --open
fi
echo "Market Playground needs Python 3.10 or newer: https://www.python.org/downloads/"
exit 1
