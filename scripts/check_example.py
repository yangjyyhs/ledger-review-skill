#!/usr/bin/env python3
"""Assert that the bundled example produces the expected findings.

Run after run_example.sh has written output/. Prints PASS/FAIL per check and
exits non-zero if any check fails.

Usage: python3 scripts/check_example.py [output_dir]
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "output"
FAKE_SECRET = "FAKE-sample-key-not-real-9f8e7d6c5b4a"
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))


def signal_locations(inspection, name):
    return [hit["at"] for f in inspection["files"] for hit in f.get("signals", {}).get(name, [])]


def flat_items(checklist):
    """Map item title -> status, descending into metric children."""
    found = {}
    for section in checklist["sections"]:
        stack = list(section["items"])
        while stack:
            item = stack.pop()
            found[item["title"]] = item.get("status")
            stack += item.get("children", [])
    return found


def build_fails(payload, mode="final"):
    """The validator must reject this payload."""
    path = OUT / "_bad_items.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    run = subprocess.run([sys.executable, str(ROOT / "scripts/build_report.py"), str(path), "--mode", mode,
                          "--out", str(OUT / "_bad_checklist.json")], capture_output=True, text=True)
    path.unlink()
    return run.returncode != 0


inspection = json.loads((OUT / "inspection.json").read_text(encoding="utf-8"))
final = json.loads((OUT / "checklist.json").read_text(encoding="utf-8"))
during = json.loads((OUT / "checklist_during.json").read_text(encoding="utf-8"))
html = (OUT / "qa_report.html").read_text(encoding="utf-8")

print("-- static scan")
secret_hits = signal_locations(inspection, "hardcoded_secret")
check("hardcoded key found in cell 2", any("cell 2" in at for at in secret_hits), secret_hits)
check("secret value never copied into inspection.json",
      FAKE_SECRET not in (OUT / "inspection.json").read_text(encoding="utf-8"))
overrides = signal_locations(inspection, "window_override")
check("PERIOD_END override found in cell 4", any("cell 4" in at for at in overrides), overrides)
tails = [d["tail_check"] for d in inspection["data_files"] if d.get("tail_check", {}).get("last_day_flags")]
check("partial last day 2025-10-26 found", any(t["last_date"] == "2025-10-26" for t in tails), tails)
pct = signal_locations(inspection, "pct_claim_unlabelled")
check("unlabelled pp-vs-% claim found in cell 7", any("cell 7" in at for at in pct), pct)
check("ratio of means found", bool(signal_locations(inspection, "ratio_mean")))
check("unguarded SQL division found", bool(signal_locations(inspection, "unguarded_division")))
nb = next(f for f in inspection["files"] if f["kind"] == "ipynb")
check("unexecuted plot cell found", 6 in nb["unexecuted_cells"], nb["unexecuted_cells"])

print("-- final report")
items = flat_items(final)
for title in ("來源經熟悉的人確認（前）", "比較對象可比（中）", "樣本涵蓋度（中）", "同儕審閱（後）", "負責人審閱（後）",
              "與權威數字對帳（後）"):
    check(f"left blank for a human: {title}", items.get(title) == "manual", items.get(title))
for title in ("實際資料符合設定（中）", "期末資料完整（中）", "百分點與相對變化（後）", "程式整潔（後）", "效果扣除基準（中）"):
    check(f"flagged: {title}", items.get(title) == "fail", items.get(title))
check("metric parts blank without a definition source",
      all(v == "manual" for k, v in items.items() if k.startswith(("公式", "分子", "分母"))))
check("summary sentence keeps the blank for the next action", final["summary"].endswith("接下來要＿＿＿。"))
check("HTML report is self-contained (no external scripts or styles)",
      "<script src" not in html and "<link" not in html)
check("secret value never appears in the HTML report", FAKE_SECRET not in html)

print("-- during report")
d_items = flat_items(during)
check("during mode drops final-only items", not any(t.endswith("（後）") for t in d_items))
check("metric formula judged against the named definition source", d_items.get("公式：每日 returned_on_time / items_due 再平均") == "fail")

print("-- validator guardrails")
good = json.loads((ROOT / "examples/sample_review/qa_items_final.json").read_text(encoding="utf-8"))
bad = json.loads(json.dumps(good)); bad["items"]["peer_signoff"] = {"status": "pass", "evidence": "looks fine"}
check("rejects a human-only item marked pass", build_fails(bad))
bad = json.loads(json.dumps(good)); bad["items"]["tail_complete"] = {"status": "manual", "reason": "不確定", "fix": "請人看"}
check("rejects 'unsure' on an AI item (must be fail)", build_fails(bad))
bad = json.loads(json.dumps(good)); bad["items"]["recon_to_truth"] = {"status": "pass", "evidence": "matches"}
check("rejects reconciliation judged without a source", build_fails(bad))
bad = json.loads(json.dumps(good)); bad["items"]["narrative_chain"] = {"status": "pass", "evidence": "ok"}
check("rejects a narrative pass while the action is blank", build_fails(bad))
bad = json.loads(json.dumps(good)); bad["items"]["unit_consistency"] = {"status": "pass"}
check("rejects a pass with no evidence", build_fails(bad))

failed = results.count(False)
print(f"\n{len(results) - failed}/{len(results)} checks passed")
sys.exit(1 if failed else 0)
