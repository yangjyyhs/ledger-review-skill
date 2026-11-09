#!/usr/bin/env bash
# Run the skill's scripts on the bundled flawed analysis, then verify the expected findings.
# The judgement files in examples/sample_review/ stand in for what the agent writes in step 4.
set -euo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
OUT=output
step() { printf '\n\033[1m== %s\033[0m\n' "$1"; }

step "1. Static scan (leads, not verdicts)"
$PY scripts/inspect_analysis.py examples/sample_analysis --out $OUT/inspection.json

step "2. Validate judgements and build the final-mode report (no sources named)"
$PY scripts/build_report.py examples/sample_review/qa_items_final.json --mode final \
  --inspection $OUT/inspection.json --out $OUT/checklist.json
$PY scripts/render_report.py $OUT/checklist.json $OUT/qa_report.html

step "3. Same analysis in during mode, with a metric-definition source named"
$PY scripts/build_report.py examples/sample_review/qa_items_during.json --mode during \
  --inspection $OUT/inspection.json --out $OUT/checklist_during.json
$PY scripts/render_report.py $OUT/checklist_during.json $OUT/qa_report_during.html

step "4. Check the expected issues were caught"
$PY scripts/check_example.py $OUT
