#!/usr/bin/env python3
"""Validate the agent's judgements (qa_items.json) and build checklist.json for render_report.py.

The validator is the skill's guardrail. It refuses to build a report when:
  - a human-only item is marked anything other than `manual`
  - an AI item is marked `manual` (unclear evidence must be `fail`, not "someone else's problem")
  - a reference item (metrics, reconciliation) is judged without a user-named source,
    or left `manual` when a source was named
  - a `pass` has no evidence, or a `fail`/`manual` has no reason and fix
  - a reason/fix is longer than MAX_CHARS or contains item codes
  - the summary sentence has a blank but `narrative_chain` is marked `pass`

Usage:
  python3 build_report.py qa_items.json --mode final --out checklist.json [--inspection inspection.json]
"""
import argparse
import datetime as dt
import json
import re
from pathlib import Path

ALLOWED = {"pass", "fail", "manual", "na"}
ACTIONS = {"pass": "AI 已檢查", "fail": "AI 已檢查", "manual": "待人工", "na": "AI 已檢查"}
TIMING = {"before": "前", "during": "中", "final": "後"}
MODE_TIMINGS = {"during": {"before", "during"}, "final": {"before", "during", "final"}}
BANNED = re.compile(r"§|\b[A-I]\d{1,2}\b")
MAX_CHARS = 80
BLANK = "＿＿＿"
STORY_PARTS = ("why", "what", "finding", "how")
METRIC_PARTS = (("formula", "公式"), ("numerator", "分子"), ("denominator", "分母"))
# Inspection signals worth showing in the report as leads (never as verdicts).
LEAD_LABELS = {
    "hardcoded_secret": "程式裡寫死的密碼或 token（內容已隱藏）",
    "window_override": "時間區間變數被後面的程式改掉",
    "partial_last_day": "最後一天的資料量明顯偏低",
    "pct_claim_unlabelled": "百分比變化沒寫清楚是百分點還是相對變化",
    "ratio_mean": "把比例再取平均",
    "unguarded_division": "SQL 除法沒有防止分母為 0",
    "date_between_cast": "DATE() BETWEEN 會把結束日整天算進來",
    "hardcoded_date": "寫死的日期",
    "todo_debug": "TODO 或除錯程式",
    "absolute_path": "寫死的個人路徑",
}


def definitions():
    return json.loads(Path(__file__).with_name("items.json").read_text(encoding="utf-8"))["sections"]


def check_text(label, field, text, errors):
    if BANNED.search(text):
        errors.append(f"{label}: {field} must not contain § or item codes")
    if len(text) > MAX_CHARS:
        errors.append(f"{label}: {field} is longer than {MAX_CHARS} characters; say it more simply")


def check_entry(label, entry, owner, errors, source=""):
    status = entry.get("status")
    if status not in ALLOWED:
        errors.append(f"{label}: status must be one of {sorted(ALLOWED)}")
        return
    if owner == "human" and status != "manual":
        errors.append(f"{label}: human-only item, must be manual")
    if owner == "ai" and status == "manual":
        errors.append(f"{label}: AI item; unclear or no evidence means fail, not manual")
    if owner == "reference" and not source and status != "manual":
        errors.append(f"{label}: no source was named, so it must stay manual")
    if owner == "reference" and source and status == "manual":
        errors.append(f"{label}: a source was named, so the AI must judge it")
    if status == "pass" and not str(entry.get("evidence", "")).strip():
        errors.append(f"{label}: pass requires evidence")
    required = {"fail": ("reason", "fix"), "manual": ("reason", "fix"), "na": ("reason",)}.get(status, ())
    for field in required:
        if not str(entry.get(field, "")).strip():
            errors.append(f"{label}: missing {field}")
    for field in ("reason", "fix"):
        if entry.get(field):
            check_text(label, field, str(entry[field]), errors)


def four_lines(entry, standard):
    status = entry["status"]
    reason = entry.get("reason", "").strip() if status != "pass" else "無"
    fix = entry.get("fix", "").strip() if status in {"fail", "manual"} else "無"
    if status == "na":
        reason = f"不適用，{reason}"
    lines = [f"**檢查狀態：** {ACTIONS[status]}", f"**通過標準：** {standard}",
             f"**未通過原因：** {reason}", f"**建議修法：** {fix}"]
    if status == "pass":
        lines.append(f"**證據：** {entry['evidence']}")
    return "\n\n".join(lines)


def report_status(status):
    return "info" if status == "na" else status


def build_metrics(metrics, source, errors):
    groups = []
    standard = f"和 {source} 的定義一致" if source else "和指定的定義來源一致"
    for metric in metrics:
        name = str(metric.get("name", "")).strip()
        if not name:
            errors.append("metrics: every metric needs a name")
            continue
        children = []
        for key, label in METRIC_PARTS:
            entry = metric.get(key)
            if not isinstance(entry, dict) or not str(entry.get("text", "")).strip():
                errors.append(f"metric {name}: missing {key}")
                continue
            check_entry(f"metric {name} {key}", entry, "reference", errors, source)
            if entry.get("status") in ALLOWED:
                children.append({"title": f"{label}：{entry['text']}", "status": report_status(entry["status"]),
                                 "detail": four_lines(entry, standard)})
        groups.append({"title": name, "children": children})
    return groups


def story_sentence(parts):
    def part(key):
        return str(parts.get(key, "")).strip() or BLANK
    return (f"我們看到{part('why')}這個問題，於是分析{part('what')}；"
            f"結果顯示{part('finding')}，接下來要{part('how')}。")


def leads_section(inspection):
    """Turn scanner output into an info-only section so the reader sees where the agent looked."""
    items = []
    for name, label in LEAD_LABELS.items():
        locations = []
        for f in inspection.get("files", []):
            locations += [hit["at"] for hit in f.get("signals", {}).get(name, [])]
        if name == "partial_last_day":
            for d in inspection.get("data_files", []):
                for flag in d.get("tail_check", {}).get("last_day_flags", []):
                    locations.append(f"{d['path']} {d['tail_check']['last_date']} {flag['column']}："
                                     f"{flag['last_value']} vs 近期中位數 {flag['recent_median']}")
        if locations:
            body = "\n".join(f"- `{loc}`" for loc in locations[:12])
            items.append({"title": f"{label}（{len(locations)}）", "status": "info", "detail": body})
    if not items:
        return None
    return {"title": "掃描線索（只是線索，不是判定）",
            "desc": "以下是靜態掃描找到的位置。判定以上面各項為準。", "items": items}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("qa_items")
    parser.add_argument("--mode", choices=["during", "final"], default="final")
    parser.add_argument("--out", required=True)
    parser.add_argument("--inspection", help="inspection.json from inspect_analysis.py (optional)")
    args = parser.parse_args()
    data = json.loads(Path(args.qa_items).read_text(encoding="utf-8"))
    entries = data.get("items", {})
    metric_source = str(data.get("metric_source", "")).strip()
    recon_source = str(data.get("recon_source", "")).strip()
    story_parts = data.get("story") or {}
    allowed_timings = MODE_TIMINGS[args.mode]
    errors, sections = [], []
    known = {row[0] for section in definitions() for row in section["items"]}
    for extra in sorted(set(entries) - known):
        errors.append(f"{extra}: not a checklist item")
    for section in definitions():
        items = []
        if section["id"] == "metrics":
            metrics = data.get("metrics") or []
            if not metrics:
                errors.append("metrics: list at least one key metric")
            items = build_metrics(metrics, metric_source, errors)
        for key, title, standard, timing, _severity, owner in section["items"]:
            if timing not in allowed_timings:
                if key in entries:
                    errors.append(f"{key}: timing '{timing}' is out of scope in {args.mode} mode; remove it")
                continue
            entry = entries.get(key)
            if entry is None:
                errors.append(f"{key}: missing judgement")
                continue
            source = recon_source if owner == "reference" else ""
            check_entry(key, entry, owner, errors, source)
            if entry.get("status") not in ALLOWED:
                continue
            if source:
                standard = f"{standard}。對帳來源：{source}"
            items.append({"title": f"{title}（{TIMING[timing]}）", "status": report_status(entry["status"]),
                          "detail": four_lines(entry, standard)})
        if items:
            sections.append({"title": section["title"], "items": items})
    for key in STORY_PARTS:
        if story_parts.get(key):
            check_text("story", key, str(story_parts[key]), errors)
    missing = [key for key in STORY_PARTS if not str(story_parts.get(key, "")).strip()]
    if entries.get("narrative_chain", {}).get("status") == "pass" and missing:
        errors.append("narrative_chain: the summary sentence has blanks, so it cannot pass")
    if errors:
        raise SystemExit("qa_items.json has problems:\n- " + "\n- ".join(errors))
    if args.inspection:
        leads = leads_section(json.loads(Path(args.inspection).read_text(encoding="utf-8")))
        if leads:
            sections.append(leads)
    mode_label = "分析中（只看前、中）" if args.mode == "during" else "交付前（全部項目）"
    meta = [["分析", data.get("target", "")], ["模式", mode_label], ["QA 日期", dt.date.today().isoformat()],
            ["Key metrics 定義來源", metric_source or "（未指定，相關項目留給人工）"],
            ["數字對帳來源", recon_source or "（未指定，相關項目留給人工）"]]
    if data.get("scope_note"):
        meta.append(["範圍說明", data["scope_note"]])
    summary = story_sentence(story_parts)
    payload = {"title": data.get("title", "分析 QA 報告"), "meta": meta, "summary": summary, "sections": sections}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    main()
