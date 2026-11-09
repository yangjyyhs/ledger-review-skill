#!/usr/bin/env python3
"""Render checklist.json into one self-contained HTML QA report (no external assets).

checklist.json (written by build_report.py):
{
  "title": "Report title",
  "meta": [["label", "value"], ...],     # shown as a small table
  "summary": "Why-What-How sentence",
  "sections": [
    {"title": "Section", "desc": "markdown (optional)",
     "items": [
       {"title": "Item", "status": "pass|fail|manual|info",
        "detail": "markdown (optional)",
        "children": [ ...same shape... ]}  # optional, nested drill-down
     ]}
  ]
}
Section and parent status roll up from children: any fail -> fail,
else any manual -> manual, else pass. Manual (human-only) items get a checkbox
whose state is remembered in the reader's browser (localStorage), so a reviewer
can tick them off without editing the file.

Markdown subset in detail/summary/desc: paragraphs, "- " lists, "| a | b |" tables,
``` code blocks, `code`, **bold**, [text](url).

Usage: python3 render_report.py checklist.json qa_report.html
"""
import html
import json
import re
import sys
from pathlib import Path

ORDER = {"fail": 0, "manual": 1, "pass": 2, "info": 3}
BADGE = {"pass": ("✅", "通過"), "fail": ("❌", "未通過"), "manual": ("", "待人工"), "info": ("－", "不適用或參考")}


# ---------------------------------------------------------------- markdown subset

def inline(s):
    s = html.escape(s, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', s)
    return s


def md(text):
    if not text:
        return ""
    out, lines, i = [], text.strip("\n").split("\n"), 0
    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith("```"):
            buf, i = [], i + 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            out.append("<pre>" + html.escape("\n".join(buf)) + "</pre>")
            i += 1
        elif ln.strip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            if rows:
                head = "".join(f"<th>{inline(c)}</th>" for c in rows[0])
                body = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows[1:])
                out.append(f'<div class="tw"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')
        elif re.match(r"\s*- ", ln):
            items = []
            while i < len(lines) and re.match(r"\s*- ", lines[i]):
                item = re.sub(r"^\s*- ", "", lines[i])
                items.append(f"<li>{inline(item)}</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
        elif not ln.strip():
            i += 1
        else:
            buf = []
            while i < len(lines) and lines[i].strip() and not re.match(r"\s*(- |\||```)", lines[i]):
                buf.append(inline(lines[i]))
                i += 1
            out.append("<p>" + "<br>".join(buf) + "</p>")
    return "\n".join(out)


# ---------------------------------------------------------------- roll-up

def rollup(item):
    kids = item.get("children") or []
    for k in kids:
        rollup(k)
    if kids and "status" not in item:
        item["status"] = min((k["status"] for k in kids), key=lambda s: ORDER.get(s, 9))
    item.setdefault("status", "info")
    return item["status"]


def counts(items):
    c = {k: 0 for k in ORDER}
    for it in items:
        if it.get("children"):
            sub = counts(it["children"])
            for k in c:
                c[k] += sub[k]
        else:
            c[it["status"]] = c.get(it["status"], 0) + 1
    return c


# ---------------------------------------------------------------- html

def badge(status):
    sym, label = BADGE.get(status, ("·", status))
    return f'<span class="b b-{status}" title="{label}">{sym}<span class="bl">{label}</span></span>'


def render_item(it, path):
    kids = it.get("children") or []
    st = it["status"]
    check = ""
    if st == "manual" and not kids:
        check = f'<input type="checkbox" class="mc" data-k="{path}" aria-label="完成">'
    body = md(it.get("detail", "")) + "".join(render_item(k, f"{path}.{j}") for j, k in enumerate(kids))
    head = f'{check}{badge(st)}<span class="it">{inline(it["title"])}</span>'
    if not body:
        return f'<div class="row s-{st}">{head}</div>'
    opened = " open" if st == "fail" else ""
    return f'<details class="row s-{st}"{opened}><summary>{head}</summary><div class="body">{body}</div></details>'


CSS = """
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1f;--mute:#6b6b70;--line:#e3e3e0;--code:#f0f0ec;
--pass:#1f7a4d;--pass-bg:#e6f4ec;--fail:#b42318;--fail-bg:#fdecea;--warn:#a15c07;--warn-bg:#fff4e0;
--manual:#4b5563;--manual-bg:#eef0f3;--info:#3657a8;--info-bg:#eaf0fb}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#141416;--card:#1d1d20;--ink:#ececef;
--mute:#9a9aa3;--line:#2f2f34;--code:#26262b;--pass:#5cc58f;--pass-bg:#183526;--fail:#ff8a7a;--fail-bg:#3d1c19;
--warn:#f2b05e;--warn-bg:#3a2a12;--manual:#b5bcc8;--manual-bg:#2a2d33;--info:#8fb0ff;--info-bg:#1e2a45}}
:root[data-theme="dark"]{--bg:#141416;--card:#1d1d20;--ink:#ececef;--mute:#9a9aa3;--line:#2f2f34;--code:#26262b;
--pass:#5cc58f;--pass-bg:#183526;--fail:#ff8a7a;--fail-bg:#3d1c19;--warn:#f2b05e;--warn-bg:#3a2a12;
--manual:#b5bcc8;--manual-bg:#2a2d33;--info:#8fb0ff;--info-bg:#1e2a45}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang TC","Noto Sans TC","Segoe UI",sans-serif}
main{max-width:1040px;margin:0 auto;padding:28px 16px 64px}
h1{font-size:24px;margin:0 0 6px}h2{font-size:18px;margin:0}
.meta-t{font-size:13px;color:var(--mute);margin:8px 0 18px}.meta-t td{padding:1px 14px 1px 0}
.verdict{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin-bottom:18px}
.tiles{display:flex;gap:10px;flex-wrap:wrap;margin:6px 0 4px}
.tile{flex:1 1 120px;border-radius:10px;padding:10px 12px;font-size:13px}
.tile b{display:block;font-size:22px;line-height:1.2}
.t-pass{background:var(--pass-bg);color:var(--pass)}.t-fail{background:var(--fail-bg);color:var(--fail)}
.t-warn{background:var(--warn-bg);color:var(--warn)}.t-manual{background:var(--manual-bg);color:var(--manual)}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;margin:14px 0;overflow:hidden}
section>details>summary{display:flex;align-items:center;gap:10px;padding:14px 16px;cursor:pointer;list-style:none}
section>details>summary::-webkit-details-marker,.row>summary::-webkit-details-marker{display:none}
.sec-c{margin-left:auto;font-size:12px;color:var(--mute);white-space:nowrap}
.sec-desc{padding:0 16px;color:var(--mute);font-size:14px}
.rows{padding:4px 10px 12px}
.row{border-top:1px solid var(--line)}.rows>.row:first-child{border-top:0}
.row>summary,div.row{display:flex;align-items:flex-start;gap:8px;padding:8px 6px;cursor:pointer;list-style:none}
div.row{cursor:default}
.row>summary::before{content:"▸";color:var(--mute);width:10px;flex:none;transition:transform .15s}
.row[open]>summary::before{transform:rotate(90deg)}div.row::before{content:"";width:10px;flex:none}
.it{flex:1;min-width:0}.meta{display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end}
.tag{font-size:11px;padding:1px 7px;border-radius:99px;background:var(--code);color:var(--mute);white-space:nowrap}
.tag.fresh{background:var(--info-bg);color:var(--info)}.tag.stale{background:var(--warn-bg);color:var(--warn)}
.body{padding:2px 6px 10px 30px;font-size:14px}.body .row{border-top:1px dashed var(--line)}
.b{display:inline-flex;align-items:center;gap:4px;flex:none;font-size:12px;font-weight:600;padding:1px 8px;border-radius:99px}
.b-pass{background:var(--pass-bg);color:var(--pass)}.b-fail{background:var(--fail-bg);color:var(--fail)}
.b-warn{background:var(--warn-bg);color:var(--warn)}.b-manual{background:var(--manual-bg);color:var(--manual)}
.b-info{background:var(--info-bg);color:var(--info)}
.row .b .bl{display:none}section>details>summary .b .bl{display:inline}
.mc{margin:4px 0 0;flex:none;width:16px;height:16px}
.row.done>summary .it,div.row.done .it{text-decoration:line-through;color:var(--mute)}
code{background:var(--code);padding:1px 5px;border-radius:4px;font-size:.92em;word-break:break-word}
pre{background:var(--code);padding:10px;border-radius:8px;overflow:auto;font-size:13px;white-space:pre-wrap}
.tw{overflow-x:auto}table{border-collapse:collapse;font-size:13px;margin:6px 0}
th,td{border:1px solid var(--line);padding:4px 8px;text-align:left;vertical-align:top}
th{background:var(--code)}ul{margin:4px 0;padding-left:20px}p{margin:6px 0}
.vt{font-size:17px;font-weight:600;margin:12px 0 0}
.tools{display:flex;gap:8px;margin:0 0 6px}.tools button{font:inherit;font-size:12px;border:1px solid var(--line);
background:var(--card);color:var(--ink);border-radius:8px;padding:3px 10px;cursor:pointer}
@media (max-width:640px){.meta{display:none}.body{padding-left:14px}}
"""

JS = """
const K='qa:'+location.pathname;let saved={};try{saved=JSON.parse(localStorage.getItem(K)||'{}')}catch(e){}
document.querySelectorAll('.mc').forEach(cb=>{const row=cb.closest('.row');cb.checked=!!saved[cb.dataset.k];
row.classList.toggle('done',cb.checked);cb.addEventListener('click',e=>e.stopPropagation());
cb.addEventListener('change',()=>{saved[cb.dataset.k]=cb.checked;row.classList.toggle('done',cb.checked);
try{localStorage.setItem(K,JSON.stringify(saved))}catch(e){}})});
document.getElementById('ex').onclick=()=>document.querySelectorAll('details').forEach(d=>d.open=true);
document.getElementById('co').onclick=()=>document.querySelectorAll('details').forEach(d=>d.open=false);
document.getElementById('ff').onclick=()=>document.querySelectorAll('details').forEach(d=>
  d.open=!!d.querySelector('.b-fail'));
"""


def render(doc):
    total = {k: 0 for k in ORDER}
    secs = []
    for si, sec in enumerate(doc["sections"]):
        for it in sec["items"]:
            rollup(it)
        st = min((it["status"] for it in sec["items"]), key=lambda s: ORDER.get(s, 9)) if sec["items"] else "info"
        c = counts(sec["items"])
        for k in total:
            total[k] += c[k]
        parts = [f"{c[k]} {BADGE[k][1]}" for k in ("fail", "manual", "pass") if c[k]]
        rows = "".join(render_item(it, f"s{si}.{j}") for j, it in enumerate(sec["items"]))
        secs.append(f'<section><details open><summary>{badge(st)}<h2>{inline(sec["title"])}</h2>'
                    f'<span class="sec-c">{" · ".join(parts)}</span></summary>'
                    f'<div class="sec-desc">{md(sec.get("desc", ""))}</div><div class="rows">{rows}</div></details></section>')
    tiles = "".join(f'<div class="tile t-{k}"><b>{total[k]}</b>{BADGE[k][1]}</div>'
                    for k in ("fail", "manual", "pass"))
    meta = "".join(f"<tr><td>{inline(a)}</td><td>{inline(b)}</td></tr>" for a, b in doc.get("meta", []))
    return f"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(doc["title"])}</title>
<style>{CSS}</style></head><body><main>
<h1>{inline(doc["title"])}</h1><table class="meta-t">{meta}</table>
<div class="verdict"><div class="tiles">{tiles}</div><p class="vt">{inline(doc.get("summary", ""))}</p></div>
<div class="tools"><button id="ff">只展開未通過</button><button id="ex">全部展開</button><button id="co">全部收合</button></div>
{"".join(secs)}</main><script>{JS}</script></body></html>"""


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    doc = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    Path(sys.argv[2]).parent.mkdir(parents=True, exist_ok=True)
    Path(sys.argv[2]).write_text(render(doc), encoding="utf-8")
    print(f"written: {sys.argv[2]}")


if __name__ == "__main__":
    main()
