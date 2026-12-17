#!/bin/sh
# Relative Pfade sollen immer auf den Ordner des Startskripts zeigen.
cd "$(dirname "$0")" || exit 1
exec python3 run.py --reload "$@"
