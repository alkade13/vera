#!/bin/bash
# Double-click to start Vera (macOS). Also runs from a Linux terminal.
# Pass a workspace or flags as for launch.py, e.g. ./Vera.command ~/research
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then
  python3 launch.py "$@"
  status=$?
else
  echo "Python 3 is needed: install it from https://www.python.org/downloads/ and try again."
  status=1
fi
if [ "$status" -ne 0 ]; then
  read -r -p "Press Enter to close..." _
fi
exit "$status"
