#!/bin/bash
# Finish Palma: itd -> rule -> publish. Each stage logs separately; failures don't stop the chain.
set -uo pipefail
cd "$HOME/repos/tree-canopy-spain" || exit 1
TC=.venv/bin/tree-canopy
L=logs

echo "### itd $(date)" | tee -a "$L/run-all.log"
$TC itd --city palma --workers 2 >> "$L/itd-palma.log" 2>&1
echo "itd exit=$? trees=$(grep -c 'itd tile .* trees' "$L/itd-palma.log" 2>/dev/null)" | tee -a "$L/run-all.log"
tail -2 "$L/itd-palma.log" | tee -a "$L/run-all.log"

echo "### rule $(date)" | tee -a "$L/run-all.log"
$TC rule --city palma >> "$L/rule-palma.log" 2>&1
echo "rule exit=$?" | tee -a "$L/run-all.log"
tail -3 "$L/rule-palma.log" | tee -a "$L/run-all.log"

echo "### publish $(date)" | tee -a "$L/run-all.log"
$TC publish --city palma >> "$L/publish-palma.log" 2>&1
echo "publish exit=$?" | tee -a "$L/run-all.log"
tail -3 "$L/publish-palma.log" | tee -a "$L/run-all.log"

echo "### done $(date)" | tee -a "$L/run-all.log"
