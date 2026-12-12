#!/bin/bash
# Download the CNIG PNOA LIDA3 tiles listed in manifest.csv, verify, and report.
set -uo pipefail
DIR="$HOME/repos/tree-canopy-spain/data/raw/pnoa/palma"
cd "$DIR" || exit 1
LOG="$DIR/../download.log"
UA='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36'

fetch() {
  url="$1"; f=$(basename "${url%%\?*}")
  [ -s "$f" ] && return 0                      # resume: already complete from a previous run
  for try in 1 2 3 4 5; do
    curl -sS --fail --retry 3 --retry-delay 3 --max-time 900 -A "$UA" -o "$f.part" "$url" && break
    sleep $((try * 2))
  done
  if [ -s "$f.part" ]; then
    magic=$(head -c 4 "$f.part" 2>/dev/null)
    if [ "$magic" = "LASF" ]; then mv "$f.part" "$f"; echo "OK $(stat -f%z "$f") $f" >> "$LOG"
    else echo "BADMAGIC $magic $f" >> "$LOG"; mv "$f.part" "$f.bad"; fi
  else
    echo "FAIL $url" >> "$LOG"
  fi
}
export -f fetch
export LOG UA

: > "$LOG"
echo "### start $(date) — $(grep -c . manifest.csv) tiles" >> "$LOG"
grep -oE '^https?://[^| ]+' manifest.csv | xargs -P 6 -I{} bash -c 'fetch "{}"'

ok=$(grep -c '^OK' "$LOG" 2>/dev/null || echo 0)
fail=$(grep -cE '^(FAIL|BADMAGIC)' "$LOG" 2>/dev/null || echo 0)
echo "### done $(date) — ok=$ok failed=$fail size=$(du -sh "$DIR" | cut -f1)" >> "$LOG"
echo "SUMMARY ok=$ok failed=$fail size=$(du -sh "$DIR" | cut -f1)"
