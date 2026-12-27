"""Render findings as table / JSON / Markdown / HTML. Values never appear here."""
from __future__ import annotations

import html
import json
from collections import Counter

from .core import drift_score


def summary(findings):
    counts = Counter(f.severity for f in findings)
    score, grade = drift_score(findings)
    return counts, score, grade


def render_table(findings, usage=None) -> str:
    counts, score, grade = summary(findings)
    lines = [f"Env Doctor — drift score {score}/100 ({grade})",
             f"critical {counts['critical']}  high {counts['high']}  "
             f"medium {counts['medium']}  low {counts['low']}", ""]
    if not findings:
        lines.append("No drift found. .env, example, workflows and code agree.")
    for f in findings:
        loc = f"{f.file}:{f.line}" if f.line else f.file
        lines.append(f"[{f.severity.upper():8}] {f.rule} {f.key or '-'}  {loc}")
        lines.append(f"           {f.message}")
        lines.append(f"           fix: {f.fix}")
    if usage:
        lines += ["", "Code usage graph (var -> read sites):"]
        for name, sites in sorted(usage.items()):
            lines.append(f"  {name} -> {len(sites)} site(s), first {sites[0][0]}:{sites[0][1]}")
    return "\n".join(lines)


def render_json(findings, usage=None) -> str:
    counts, score, grade = summary(findings)
    return json.dumps({
        "drift_score": score, "grade": grade,
        "counts": {k: counts[k] for k in ("critical", "high", "medium", "low")},
        "findings": [f.to_dict() for f in findings],
        "code_usage": {k: [{"file": f, "line": l} for f, l in v]
                       for k, v in sorted((usage or {}).items())},
    }, indent=2)


def render_markdown(findings, usage=None) -> str:
    counts, score, grade = summary(findings)
    lines = [f"# Env Doctor — drift score {score}/100 ({grade})", "",
             f"Critical {counts['critical']} · High {counts['high']} · "
             f"Medium {counts['medium']} · Low {counts['low']}", ""]
    if findings:
        lines += ["| Severity | Rule | Key | Location | Problem | Fix |",
                  "|---|---|---|---|---|---|"]
        for f in findings:
            loc = f"{f.file}:{f.line}" if f.line else f.file
            lines.append(f"| {f.severity} | {f.rule} | `{f.key}` | {loc} | {f.message} | {f.fix} |")
    else:
        lines.append("No drift found.")
    if usage:
        lines += ["", "## Code usage graph", ""]
        for name, sites in sorted(usage.items()):
            lines.append(f"- `{name}` — {len(sites)} read site(s)")
    return "\n".join(lines) + "\n"


_SEV_COLOR = {"critical": "#b00020", "high": "#d84315", "medium": "#ef6c00", "low": "#616161"}


def render_html(findings, usage=None) -> str:
    counts, score, grade = summary(findings)
    rows = "".join(
        f'<tr><td style="color:{_SEV_COLOR[f.severity]}"><b>{html.escape(f.severity)}</b></td>'
        f"<td>{html.escape(f.rule)}</td><td><code>{html.escape(f.key)}</code></td>"
        f"<td>{html.escape(f.file)}:{f.line}</td><td>{html.escape(f.message)}</td>"
        f"<td>{html.escape(f.fix)}</td></tr>"
        for f in findings) or '<tr><td colspan="6">No drift found.</td></tr>'
    usage_rows = "".join(
        f"<li><code>{html.escape(k)}</code> — {len(v)} read site(s)</li>"
        for k, v in sorted((usage or {}).items()))
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Env Doctor report</title>
<style>body{{font-family:system-ui,sans-serif;margin:2rem;color:#222}}
table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #ddd;padding:.4rem;text-align:left}}
.score{{font-size:2.2rem;font-weight:700}}</style></head><body>
<h1>Env Doctor</h1>
<p class="score">{score}/100</p><p>{html.escape(grade)} — critical {counts['critical']},
high {counts['high']}, medium {counts['medium']}, low {counts['low']}.
Values are never shown in this report.</p>
<table><tr><th>Severity</th><th>Rule</th><th>Key</th><th>Location</th><th>Problem</th><th>Fix</th></tr>
{rows}</table>
<h2>Code usage graph</h2><ul>{usage_rows or '<li>No code reads found.</li>'}</ul>
</body></html>
"""
