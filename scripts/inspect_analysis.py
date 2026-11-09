#!/usr/bin/env python3
"""Static scan of an analysis folder. Produces *leads* for the reviewer, not verdicts.

Reads .ipynb, .sql, .py, .md and .html files. It never executes code.
Data files are listed by name and size only; the optional tail-completeness
check reads small CSV files and keeps nothing but per-date aggregates.

Signals (each with file:line or cell:line locations):
  hardcoded_secret     token / password / key literal in code (value is masked)
  window_override      a date-window variable (START, END, *_date...) assigned again later
  hardcoded_date       date literal in code or SQL
  ratio_mean           mean of a rate column (ratio of means instead of ratio of sums)
  unguarded_division   SQL division with no NULLIF / SAFE_DIVIDE guard on the denominator
  date_between_cast    DATE(ts) BETWEEN ... (inclusive end day, often partial)
  pct_claim_unlabelled prose compares two percentages and states a change without saying
                       percentage points vs relative percent
  todo_debug, absolute_path, api_call, plot, null_check, dedup, merge, row_count, ...
Notebook health: error cells, unexecuted code cells, out-of-order execution.

Usage: python3 inspect_analysis.py <file-or-folder> --out inspection.json [--no-data-check]
"""
import argparse
import csv
import json
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

CODE_EXT = {".sql", ".py"}
TEXT_EXT = {".md", ".html"}
DATA_EXT = {".csv", ".parquet", ".xlsx", ".xls", ".tsv", ".feather", ".pkl"}
LARGE_FOLDER = 80
MAX_CSV_BYTES = 50 * 1024 * 1024
TAIL_RATIO = 0.6          # last day below 60% of the recent median -> flag
TAIL_LOOKBACK = 7
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".ipynb_checkpoints", "qa", "archive", "output"}
# Never open anything that looks like a credential file.
SKIP_NAME = re.compile(r"(token|secret|credential|service.?account|\.env$|key.*\.json$|\.pem$)", re.I)

TABLE = re.compile(r"`([A-Za-z][\w-]*\.[A-Za-z_]\w*\.[A-Za-z_][\w*]*)`")
PATTERNS = {
    "join": r"\b(?:LEFT |RIGHT |INNER |FULL |CROSS )?JOIN\b",
    "merge": r"\.(?:merge|join)\(",
    "row_count": r"(?:\.shape|len\(|COUNT\(\*\)|\.nunique\(|validate\s*=)",
    "groupby": r"(?:\.groupby\(|GROUP BY)",
    "average": r"(?:\.mean\(|\bAVG\()",
    "percentile": r"(?:\.quantile\(|\.describe\(|\.median\(|APPROX_QUANTILES|PERCENTILE)",
    "dedup": r"(?:drop_duplicates|COUNT\(\s*DISTINCT|\.nunique\(|ROW_NUMBER\(\)|QUALIFY)",
    "null_check": r"(?:isna\(|isnull\(|notna\(|IS NULL|IS NOT NULL|fillna\(|IFNULL\(|COALESCE\()",
    "ratio_mean": r"(?:rate|ratio|pct|percent|cvr|conv)\w*['\"]?\]?\.mean\(",
    "api_call": r"(?:requests\.(?:get|post|put)\(|httpx\.|aiohttp\.|urllib\.request|session\.(?:get|post)\()",
    "api_pagination": r"(?:next_page|nextPage|page_token|pageToken|cursor)",
    "api_status_check": r"(?:raise_for_status|status_code)",
    "cache_file": r"(?:read_parquet|read_csv|read_excel|to_parquet|to_csv|to_excel)",
    "plot": r"(?:plt\.|sns\.|px\.|go\.Figure|\.plot\()",
    "hardcoded_date": r"['\"]\d{4}-\d{2}-\d{2}['\"]",
    "date_between_cast": r"DATE\([^)]*\)\s+BETWEEN",
    "timezone": r"(?:UTC[+-]\d|AT TIME ZONE|tz_convert|tz_localize)",
    "todo_debug": r"(?:TODO|FIXME|XXX|HACK|pdb\.set_trace|breakpoint\(\))",
    "absolute_path": r"(?:/(?:Users|home)/|[A-Z]:\\\\(?:Users)\\\\)[\w.@-]+",
}
PATTERNS = {name: re.compile(rx, re.I if name != "hardcoded_date" else 0) for name, rx in PATTERNS.items()}
SECRET = re.compile(
    r"(?:(?:token|api[_-]?key|password|passwd|secret)\w*['\"]?\s*[:=]\s*['\"][A-Za-z0-9_\-./+=]{16,}['\"]"
    r"|(?:Bearer|Basic)\s+[A-Za-z0-9_\-./+=]{16,})", re.I)
WINDOW_VAR = re.compile(r"^\s*([A-Z_]*(?:START|END|FROM|TO|DATE|WINDOW)[A-Z_]*|\w*_date|start\w*|end\w*)\s*=(?!=)\s*(.+)$")
SQL_DIV = re.compile(r"\)\s*/\s*(?!NULLIF)(?:COUNT|SUM)\(", re.I)
PCT = re.compile(r"\d+(?:\.\d+)?\s*%")
CHANGE_WORD = re.compile(r"(increase|decrease|lift|uplift|growth|grew|rose|climb\w*|improv\w*|declin\w*|drop|fell|higher|lower|提升|增加|下降|成長|減少)", re.I)
PP_WORD = re.compile(r"(\bpp\b|p\.p\.|percentage point|百分點|relative|相對)", re.I)


def add(out, name, where, code):
    out.setdefault(name, []).append({"at": where, "code": code})


def scan_lines(text, where, out, assigned):
    """Pattern-match code line by line. `assigned` tracks window variables across cells."""
    for lineno, line in enumerate(text.splitlines(), 1):
        at = f"{where}:L{lineno}"
        if SECRET.search(line):
            add(out, "hardcoded_secret", at, "(value hidden)")
            continue
        for name, rx in PATTERNS.items():
            if rx.search(line):
                add(out, name, at, line.strip()[:140])
        if SQL_DIV.search(line) and "SAFE_DIVIDE" not in line.upper():
            add(out, "unguarded_division", at, line.strip()[:140])
        match = WINDOW_VAR.match(line)
        if match:
            var = match.group(1)
            if var in assigned:
                add(out, "window_override", at,
                    f"{var} reassigned (first set at {assigned[var]}): {line.strip()[:100]}")
            else:
                assigned[var] = at


def scan_prose(text, where, out):
    for lineno, line in enumerate(text.splitlines(), 1):
        for sentence in re.split(r"(?<=[.。!?])\s+", line):
            if len(PCT.findall(sentence)) >= 2 and CHANGE_WORD.search(sentence) and not PP_WORD.search(sentence):
                add(out, "pct_claim_unlabelled", f"{where}:L{lineno}", sentence.strip()[:160])


def tables(text):
    return {m for m in TABLE.findall(text) if not re.search(r"\.(?:py|ipynb|csv|json|md|html|png)$", m, re.I)}


def scan_notebook(path, root):
    rel = str(path.relative_to(root)) if root.is_dir() else path.name
    try:
        nb = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return {"path": rel, "kind": "ipynb", "error": str(exc)}
    cells = nb.get("cells", [])
    result = {"path": rel, "kind": "ipynb", "cells": len(cells), "headings": [],
              "error_cells": [], "unexecuted_cells": [], "execution_counts": []}
    signals, assigned, used = {}, {}, set()
    for index, cell in enumerate(cells):
        source = "".join(cell.get("source", []))
        where = f"{rel} cell {index}"
        if cell.get("cell_type") == "markdown":
            result["headings"] += [{"cell": index, "text": ln[:100]} for ln in source.splitlines() if ln.startswith("#")]
            scan_prose(source, where, signals)
            continue
        if cell.get("cell_type") != "code" or not source.strip():
            continue
        count = cell.get("execution_count")
        if count is None:
            result["unexecuted_cells"].append(index)
        else:
            result["execution_counts"].append(count)
        for output in cell.get("outputs", []):
            if output.get("output_type") == "error":
                result["error_cells"].append({"cell": index, "error": output.get("ename", "")})
        scan_lines(source, where, signals, assigned)
        used |= tables(source)
    counts = result["execution_counts"]
    result["execution_in_order"] = counts == sorted(counts)
    result["tables"] = sorted(used)
    result["signals"] = signals
    return result


def scan_text(path, root):
    rel = str(path.relative_to(root)) if root.is_dir() else path.name
    text = path.read_text(encoding="utf-8", errors="replace")
    result = {"path": rel, "kind": path.suffix.lstrip(".")}
    signals = {}
    if path.suffix in CODE_EXT:
        scan_lines(text, rel, signals, {})
        result["tables"] = sorted(tables(text))
    else:
        result["headings"] = [ln[:100] for ln in text.splitlines() if ln.startswith("#")][:50]
        scan_prose(text, rel, signals)
    result["signals"] = signals
    return result


def walk(target, suffixes):
    if target.is_file():
        return [target] if target.suffix.lower() in suffixes else []
    found = []
    for path in sorted(target.rglob("*")):
        if not path.is_file() or SKIP_NAME.search(path.name):
            continue
        if set(path.relative_to(target).parts[:-1]) & SKIP_DIRS:
            continue
        if path.suffix.lower() in suffixes:
            found.append(path)
    return found


def tail_completeness(path):
    """Per-date totals of numeric columns; flag the last date if it is far below the recent median."""
    if path.suffix.lower() != ".csv" or path.stat().st_size > MAX_CSV_BYTES:
        return None
    with path.open(newline="", encoding="utf-8", errors="replace") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames or []
        date_col = next((f for f in fields if re.search(r"(^|_)(date|day|dt)($|_)", f, re.I)), None)
        if not date_col:
            return None
        rows_per_day, totals = Counter(), defaultdict(lambda: defaultdict(float))
        numeric = set(fields) - {date_col}
        for row in reader:
            day = (row.get(date_col) or "")[:10]
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                continue
            rows_per_day[day] += 1
            for col in list(numeric):
                try:
                    totals[col][day] += float(row[col])
                except (TypeError, ValueError):
                    numeric.discard(col)
                    totals.pop(col, None)
    days = sorted(rows_per_day)
    if len(days) < 3:
        return None
    last, prev = days[-1], days[-1 - TAIL_LOOKBACK:-1]
    checks = {"rows": {d: rows_per_day[d] for d in days}}
    checks.update({c: dict(totals[c]) for c in sorted(numeric)})
    flags = []
    for name, series in checks.items():
        median = statistics.median(series.get(d, 0) for d in prev)
        value = series.get(last, 0)
        if median > 0 and value < TAIL_RATIO * median:
            flags.append({"column": name, "last_value": round(value, 2), "recent_median": round(median, 2),
                          "ratio": round(value / median, 2)})
    return {"date_column": date_col, "first_date": days[0], "last_date": last, "days": len(days),
            "last_day_flags": flags}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target")
    parser.add_argument("--out", required=True)
    parser.add_argument("--no-data-check", action="store_true", help="list data files only, read nothing")
    args = parser.parse_args()
    target = Path(args.target).expanduser().resolve()
    if not target.exists():
        raise SystemExit(f"Analysis path not found: {target}")
    root = target if target.is_dir() else target.parent
    paths = walk(target, CODE_EXT | TEXT_EXT | {".ipynb"})
    files = [scan_notebook(p, root) if p.suffix == ".ipynb" else scan_text(p, root) for p in paths]
    data_files = []
    for path in walk(target, DATA_EXT)[:200]:
        entry = {"path": str(path.relative_to(root)), "bytes": path.stat().st_size}
        if not args.no_data_check:
            tail = tail_completeness(path)
            if tail:
                entry["tail_check"] = tail
        data_files.append(entry)
    totals = Counter()
    for item in files:
        for name, found in item.get("signals", {}).items():
            totals[name] += len(found)
    partial = [d["path"] for d in data_files if d.get("tail_check", {}).get("last_day_flags")]
    if partial:
        totals["partial_last_day"] = len(partial)
    report = {"target": target.name, "files": files, "data_files": data_files,
              "tables": sorted({t for f in files for t in f.get("tables", [])}),
              "signal_counts": dict(sorted(totals.items()))}
    out = Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"files {len(files)}, tables {len(report['tables'])}, data files {len(data_files)}")
    if len(files) > LARGE_FOLDER:
        print(f"WARNING: more than {LARGE_FOLDER} files; this may not be a single analysis. Confirm the scope.")
    print("signals: " + ", ".join(f"{k} {v}" for k, v in report["signal_counts"].items()))
    for item in files:
        if item.get("kind") == "ipynb" and "cells" in item:
            print(f"{item['path']}: {item['cells']} cells, errors {len(item['error_cells'])}, "
                  f"unexecuted {len(item['unexecuted_cells'])}, in order {item['execution_in_order']}")
    for path in partial:
        print(f"partial last day suspected in {path}")
    print(f"written: {out}")


if __name__ == "__main__":
    main()
