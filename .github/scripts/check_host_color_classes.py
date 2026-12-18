#!/usr/bin/env python3
"""Colour-class guards for the host app.

ratchet     Loose palette classes (`text-gray-700`, …) and `dark:` variants in
            apps/host/src may not increase against the base ref. The host is
            moving to design tokens; this keeps new ones from landing meanwhile.

guaranteed  apps/host/module-guaranteed-classes.json lists palette classes that
            federated modules still rely on. It may only shrink against the base
            ref, must be sorted and unique, and with --css every entry must have
            a rule in that stylesheet (the Tailwind output of the host).

Usage: check_host_color_classes.py ratchet --base <git ref>
       check_host_color_classes.py guaranteed --base <git ref> [--css <file>]
Exit 1 with one line per offence.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

SRC = "apps/host/src"
LIST = "apps/host/module-guaranteed-classes.json"
GLOBS = ["*.ts", "*.tsx", "*.js", "*.jsx"]

_PALETTE = (
    "slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose"
)
_UTIL = "bg|text|border|ring|ring-offset|outline|divide|from|via|to|fill|stroke|accent|caret|decoration|shadow|placeholder"
PALETTE_RE = rf"({_UTIL})-({_PALETTE})-(50|[1-9]00|950)"
DARK_RE = r"dark:[a-z\[-]"
ENTRY_RE = re.compile(rf"^(?:[a-z0-9\-\[\]&>_=.]+:)*-?(?:{_UTIL})(?:-[trblxy])?-(?:(?:{_PALETTE})-(?:50|[1-9]00|950)|white|black)(?:/\d{{1,3}})?$")
_CSS_CLASS_RE = re.compile(r"\.((?:\\[0-9a-fA-F]{1,6} ?|\\.|[A-Za-z0-9_-])+)")


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


def count(pattern: str, ref: str | None) -> int:
    """Occurrences of `pattern` under SRC, in the working tree or at `ref`."""
    cmd = ["grep", "-o", "-h", "-I", "-E"]
    cmd += [] if ref else ["--untracked"]
    cmd += ["-e", pattern]
    cmd += [ref] if ref else []
    # In a git pathspec `*` also matches `/`, so this covers every depth.
    cmd += ["--", *[f"{SRC}/{g}" for g in GLOBS]]
    res = _git(*cmd)
    if res.returncode not in (0, 1):  # 1 = no match
        raise SystemExit(f"git grep failed ({ref or 'working tree'}): {res.stderr.strip()}")
    return len(res.stdout.splitlines())


def cmd_ratchet(base: str) -> int:
    offences = []
    for label, pattern in (("loose palette classes", PALETTE_RE), ("dark: variants", DARK_RE)):
        before, after = count(pattern, base), count(pattern, None)
        print(f"{label}: {before} -> {after}")
        if after > before:
            offences.append(f"{label} in {SRC} went up from {before} to {after}: use design tokens (nkz-*) instead")
    for line in offences:
        print(f"ERROR: {line}", file=sys.stderr)
    return 1 if offences else 0


def css_classes(text: str) -> set[str]:
    found = set()
    for m in _CSS_CLASS_RE.finditer(text):
        name = re.sub(r"\\([0-9a-fA-F]{1,6}) ?", lambda x: chr(int(x.group(1), 16)), m.group(1))
        found.add(re.sub(r"\\(.)", r"\1", name))
    return found


def cmd_guaranteed(base: str, css: str | None) -> int:
    offences = []
    try:
        current = json.loads(Path(LIST).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"ERROR: cannot read {LIST}: {exc}", file=sys.stderr)
        return 1
    if not isinstance(current, list) or not all(isinstance(c, str) for c in current):
        print(f"ERROR: {LIST} must be a JSON array of strings", file=sys.stderr)
        return 1
    if current != sorted(set(current)):
        offences.append(f"{LIST} must be sorted and without duplicates")
    offences += [f"{LIST}: '{c}' is not a palette colour class" for c in current if not ENTRY_RE.match(c)]

    old = _git("show", f"{base}:{LIST}")
    if old.returncode == 0:
        added = sorted(set(current) - set(json.loads(old.stdout)))
        offences += [f"{LIST}: '{c}' was added; the list may only shrink" for c in added]
    else:
        print(f"{LIST} is not in {base}: first version, growth not checked")

    if css:
        defined = css_classes(Path(css).read_text(encoding="utf-8", errors="replace"))
        offences += [f"{LIST}: '{c}' has no rule in {css}" for c in current if c not in defined]

    print(f"guaranteed classes: {len(current)}")
    for line in offences:
        print(f"ERROR: {line}", file=sys.stderr)
    return 1 if offences else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("ratchet")
    r.add_argument("--base", required=True)
    g = sub.add_parser("guaranteed")
    g.add_argument("--base", required=True)
    g.add_argument("--css")
    args = parser.parse_args()
    if args.cmd == "ratchet":
        return cmd_ratchet(args.base)
    return cmd_guaranteed(args.base, args.css)


if __name__ == "__main__":
    sys.exit(main())
