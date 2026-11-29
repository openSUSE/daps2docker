#!/bin/bash
# Backward-compatibility wrapper for daps2docker Python CLI

mydir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Prefer the sources from a local checkout over an installed version.
if [ -d "$mydir/src/daps2docker" ]; then
    export PYTHONPATH="$mydir/src${PYTHONPATH:+:$PYTHONPATH}"
    exec python3 -m daps2docker "$@"
fi

# If daps2docker executable is installed in PATH, use it
if command -v daps2docker >/dev/null 2>&1; then
    exec daps2docker "$@"
fi

echo "[ERROR] daps2docker is not installed and no local checkout was found." >&2
exit 1
