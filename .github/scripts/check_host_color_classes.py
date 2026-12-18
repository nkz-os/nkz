#!/usr/bin/env python3
"""Colour-class guards for the host app.

ratchet     Loose palette classes (`text-gray-700`, …) and `dark:` variants in
            apps/host/src may not increase against the base ref. The host is
            moving to design tokens; this keeps new ones from landing meanwhile.

guaranteed  apps/host/module-guaranteed-classes.json lists palette classes that
            federated modules still rely on. It may only shrink against the base
            ref, must be sorted and unique, and with --css every entry must have
            a rule in that stylesheet (the Tailwind output of the host).

buttons     A `<Button>` without `variant` is the accent-filled primary button.
            Text inside it must not set its own colour: such a button is being
            used as a plain clickable area and needs an explicit variant. A
            button whose own class string sets a background is left alone, and
            one whose class string is computed cannot be judged and is skipped.
            With --base, the number of buttons whose children include a block
            element (div, p, heading, list) may not increase either: Button
            has a fixed height, so a clickable row is a ListRow.

Usage: check_host_color_classes.py ratchet --base <git ref>
       check_host_color_classes.py guaranteed --base <git ref> [--css <file>]
       check_host_color_classes.py buttons [--base <git ref>]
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


_TEXT_COLOUR_RE = re.compile(
    rf"(?<![\w:/-])text-(?:(?:{_PALETTE})-(?:50|[1-9]00|950)\b|black"
    r"|nkz-(?!2xs\b|xs\b|sm\b|base\b|md\b|lg\b|xl\b|2xl\b|3xl\b|text-on-accent\b)[a-z][a-z-]*)"
)
_OWN_BG_RE = re.compile(r"(?<![\w:/-])bg-(?!opacity-|clip-|none\b|cover\b|contain\b|center\b|no-repeat\b|fixed\b)[a-z\[]")
_CLASSNAME_RE = re.compile(r"className=(?:\"([^\"]*)\"|'([^']*)'|\{)")


def _tag_end(text: str, start: int) -> int:
    """Index just past the `>` that closes the JSX opening tag starting at `start`."""
    depth = 0
    quote = ""
    i = start
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == ">" and depth == 0:
            return i + 1
        i += 1
    return len(text)


def button_offences(text: str) -> list[tuple[int, str]]:
    """(line, class) for each default-variant Button that carries its own text colour."""
    found = []
    for m in re.finditer(r"<Button(?=[\s>/])", text):
        end = _tag_end(text, m.end())
        tag = text[m.end():end]
        if re.search(r"\bvariant=", tag):
            continue
        own = ""
        cls = _CLASSNAME_RE.search(tag)
        if cls:
            if cls.group(1) is None and cls.group(2) is None:
                continue  # computed class string: cannot be judged statically
            own = cls.group(1) or cls.group(2) or ""
        if _OWN_BG_RE.search(own):
            continue
        body = ""
        if not tag.rstrip().endswith("/>"):
            close = text.find("</Button>", end)
            body = text[end:close] if close != -1 else ""
        hit = _TEXT_COLOUR_RE.search(own) or _TEXT_COLOUR_RE.search(body)
        if hit:
            found.append((text.count("\n", 0, m.start()) + 1, hit.group(0)))
    return found


_BLOCK_CHILD_RE = re.compile(r"<(?:div|p|h[1-6]|ul|ol|section)\b")


def button_block_children(text: str) -> list[int]:
    """Lines of each <Button> whose children include a block element.

    Button has a fixed height and centres its content, so block children
    overlap the neighbouring rows; a clickable row is a ListRow.
    """
    found = []
    for m in re.finditer(r"<Button(?=[\s>/])", text):
        end = _tag_end(text, m.end())
        if text[m.end():end].rstrip().endswith("/>"):
            continue
        close = text.find("</Button>", end)
        if close != -1 and _BLOCK_CHILD_RE.search(text[end:close]):
            found.append(text.count("\n", 0, m.start()) + 1)
    return found


def _block_children_at(ref: str) -> int:
    listing = _git("grep", "-l", "-I", "-e", "<Button", ref, "--", f"{SRC}/*.tsx")
    if listing.returncode not in (0, 1):
        raise SystemExit(f"git grep failed ({ref}): {listing.stderr.strip()}")
    total = 0
    for name in listing.stdout.splitlines():
        path = name.split(":", 1)[1]
        if "__tests__" in Path(path).parts:
            continue
        total += len(button_block_children(_git("show", f"{ref}:{path}").stdout))
    return total


def cmd_buttons(base: str | None = None) -> int:
    offences = 0
    if base:
        after = 0
        for path in sorted(Path(SRC).rglob("*.tsx")):
            if "__tests__" not in path.parts:
                after += len(button_block_children(path.read_text(encoding="utf-8")))
        before = _block_children_at(base)
        print(f"buttons with block children: {before} -> {after}")
        if after > before:
            offences += 1
            print(f"ERROR: buttons with block children in {SRC} went up from {before} to {after}: use ListRow for a clickable row.", file=sys.stderr)
    for path in sorted(Path(SRC).rglob("*.tsx")):
        if "__tests__" in path.parts:
            continue
        for line, cls in button_offences(path.read_text(encoding="utf-8")):
            offences += 1
            print(f"ERROR: {path}:{line}: <Button> without variant carries its own text colour ({cls}); set a variant.")
    if not offences:
        print("default-variant buttons with own text colour: 0")
    return 1 if offences else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("ratchet")
    r.add_argument("--base", required=True)
    g = sub.add_parser("guaranteed")
    g.add_argument("--base", required=True)
    g.add_argument("--css")
    b = sub.add_parser("buttons")
    b.add_argument("--base")
    args = parser.parse_args()
    if args.cmd == "buttons":
        return cmd_buttons(args.base)
    if args.cmd == "ratchet":
        return cmd_ratchet(args.base)
    return cmd_guaranteed(args.base, args.css)


if __name__ == "__main__":
    sys.exit(main())
