#!/bin/bash
# Installs Blackout Radio on this Mac. Needs the internet once. Safe to run again.
cd "$(dirname "$0")" || exit 1
say() { printf "\n%s\n" "$1"; }
fail() { printf "\nStopped: %s\n" "$1"; exit 1; }
[ "$(uname)" = "Darwin" ] || fail "this installer is for macOS."

say "1 of 4  Apple's developer tools"
if ! xcode-select -p >/dev/null 2>&1; then
  xcode-select --install
  fail "a window opened to install Apple's tools. When it finishes, run this again."
fi
echo "Found."

say "2 of 4  Radio driver"
BREW="$(command -v brew || ls /opt/homebrew/bin/brew /usr/local/bin/brew 2>/dev/null | head -1)"
if command -v rtl_tcp >/dev/null || [ -x /opt/homebrew/bin/rtl_tcp ] || [ -x /usr/local/bin/rtl_tcp ]; then
  echo "Found."
elif [ -n "$BREW" ]; then
  "$BREW" install librtlsdr || fail "Homebrew could not install librtlsdr. The lines above say why."
else
  fail "Homebrew is missing. Install it from https://brew.sh, then run this again."
fi

say "3 of 4  Python parts"
PY=""
for p in python3.14 python3.13 python3.12 python3.11 python3.10 python3 /opt/homebrew/bin/python3; do
  if command -v "$p" >/dev/null && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then PY="$p"; break; fi
done
if [ -z "$PY" ]; then
  [ -n "$BREW" ] || fail "Python 3.10 or newer is missing. Install it from https://python.org, then run this again."
  "$BREW" install python@3.13 || fail "Homebrew could not install Python."
  PY="$("$BREW" --prefix)/bin/python3.13"
fi
rm -rf .venv
"$PY" -m venv .venv && .venv/bin/pip install --quiet --upgrade pip && .venv/bin/pip install --quiet numpy scipy \
  || fail "the Python parts could not be installed. The lines above say why."
echo "Installed."

say "4 of 4  Speech to text and AI helper"
if swiftc -O -swift-version 5 helper/main.swift -o helper/blackout-ai \
     -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker helper/Info.plist 2> helper/build.log; then
  echo "Built. Checking what this Mac can do:"
  echo '{"id":1,"op":"status"}' | ./helper/blackout-ai
else
  rm -f helper/blackout-ai
  echo "The helper did not build. The radio, scanning and normal recording still work."
  echo "Smart recording and transcripts will not. Send Claude the file helper/build.log to get it fixed:"
  grep -m 5 "error:" helper/build.log
fi

say "Done."
echo "Try the simulated stations:   bash start.sh --demo"
echo "Use your dongle:              bash start.sh"
