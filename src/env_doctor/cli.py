"""env-doctor CLI. Exit 0 clean/below threshold, 1 findings, 2 error."""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from . import __version__
from .core import SEVERITY_ORDER, diagnose_advanced, write_example
from .render import render_html, render_json, render_markdown, render_table

RENDERERS = {"table": render_table, "json": render_json,
             "markdown": render_markdown, "html": render_html}


def _snapshot(root: Path, env_name: str, example_name: str):
    snap = {}
    for p in [root / env_name, root / example_name, root / ".gitignore"]:
        snap[str(p)] = p.stat().st_mtime if p.is_file() else None
    wf = root / ".github" / "workflows"
    if wf.is_dir():
        for p in sorted(wf.glob("*.y*ml")):
            snap[str(p)] = p.stat().st_mtime
    return snap


def run_once(args) -> int:
    root = Path(args.path)
    if not root.is_dir():
        print(f"error: {root} is not a directory", file=sys.stderr)
        return 2
    try:
        if args.write_example:
            added = write_example(root, args.env, args.example)
            print(f"Added {len(added)} key(s) to {args.example}: {', '.join(added) or 'none'}")
        findings, usage = diagnose_advanced(root, args.env, args.example)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    out = RENDERERS[args.format](findings, usage if args.graph else None)
    if args.output:
        Path(args.output).write_text(out, encoding="utf-8")
        print(f"Report written to {args.output}")
    else:
        print(out)
    threshold = SEVERITY_ORDER["medium" if args.strict else args.fail_on]
    return 1 if any(SEVERITY_ORDER[f.severity] >= threshold for f in findings) else 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="env-doctor",
        description="Compare .env, .env.example, GitHub workflow env/secrets and code usage. Values are never printed.")
    p.add_argument("path", nargs="?", default=".", help="project root (default: .)")
    p.add_argument("--env", default=".env")
    p.add_argument("--example", default=".env.example")
    p.add_argument("--format", choices=sorted(RENDERERS), default="table")
    p.add_argument("--output", help="write report to this file instead of stdout")
    p.add_argument("--fail-on", choices=sorted(SEVERITY_ORDER), default="high")
    p.add_argument("--strict", action="store_true", help="fail on medium and above")
    p.add_argument("--graph", action="store_true", help="include code usage graph")
    p.add_argument("--write-example", action="store_true",
                   help="append missing keys to .env.example with empty placeholders (never copies values)")
    p.add_argument("--watch", action="store_true", help="re-run when env/workflow files change")
    p.add_argument("--interval", type=float, default=2.0, help="watch poll seconds")
    p.add_argument("--version", action="version", version=f"env-doctor {__version__}")
    args = p.parse_args(argv)
    if not args.watch:
        return run_once(args)
    root = Path(args.path)
    last = None
    print("Watching for changes (Ctrl+C to stop)…")
    try:
        while True:
            snap = _snapshot(root, args.env, args.example)
            if snap != last:
                last = snap
                run_once(args)
                print("—")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
