#!/usr/bin/env python3
"""Mechanical repair of a Markdown/text file produced by a document conversion.

Fixes only what is deterministic and content-preserving:
  - file encoding (UTF-16, BOM, CRLF) -> UTF-8 without BOM, LF
  - mojibake (wrong code page) -> restored accents and punctuation
  - ligatures and soft hyphens
  - lone list markers, Unicode bullets, runs of spaces, trailing spaces
  - hard-wrapped lines inside paragraphs (conservative, see _common.can_join)
  - excess blank lines

Headings, emphasis and list nesting are NOT touched here: they need the model's judgment.

Usage:
  repair_text.py FILE                 in place, original saved as FILE.orig (even if unchanged)
  repair_text.py FILE -o OUT          write OUT, leave FILE alone
  repair_text.py FILE --dry-run       report only
"""

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _common import (  # noqa: E402
    LIST_RE,
    SPACES_RE,
    badness,
    best_mojibake_fix,
    can_join,
    classify,
    decode_bytes,
    natural_share,
    setup_stdout,
    split_eol,
    strip_artifacts,
    wrap_width,
)

_LONE_MARKER = re.compile(r"^(\s*)([-*+•●▪◦·])\s*$")
_UNICODE_BULLET = re.compile(r"^(\s*)[•●▪◦·](\s+)")
_CODE_SPAN = re.compile(r"(`[^`]*`)")


def merge_lone_bullets(lines, stats):
    """'-', blank line(s), 'Text' -> '- Text'. Also maps Unicode bullets to '-'."""
    kinds = classify(lines)
    out, i = [], 0
    while i < len(lines):
        line = lines[i]
        lone = _LONE_MARKER.match(line)
        if kinds[i] == "list" and lone and (i == 0 or kinds[i - 1] == "blank"):
            j = i + 1
            while j < len(lines) and kinds[j] == "blank":
                j += 1
            if j < len(lines) and kinds[j] == "text":
                out.append(f"{lone.group(1)}- {lines[j].strip()}")
                stats["lone list markers merged with their text"] += 1
                i = j + 1
                continue
        if kinds[i] == "list" and _UNICODE_BULLET.match(line):
            line = _UNICODE_BULLET.sub(r"\1- ", line)
            stats["Unicode bullets replaced by '-'"] += 1
        out.append(line)
        i += 1
    return out


def clean_spaces(lines, stats):
    """Collapse inner runs of spaces, drop trailing spaces (keeping explicit hard breaks)."""
    kinds = classify(lines)
    out = []
    for idx, line in enumerate(lines):
        if kinds[idx] in ("code", "fence", "table"):
            out.append(line)
            continue
        indent = line[: len(line) - len(line.lstrip(" \t"))]
        body = line[len(indent):]
        hard_break = (
            re.search(r"[ \t]{2,}$", body) is not None
            and idx + 1 < len(lines)
            and kinds[idx + 1] in ("text", "list")
        )
        stripped = body.rstrip()
        if SPACES_RE.search(stripped):
            stats["lines with runs of spaces collapsed"] += 1
        parts = _CODE_SPAN.split(stripped)
        for k in range(0, len(parts), 2):
            parts[k] = SPACES_RE.sub(" ", parts[k])
        new = indent + "".join(parts)
        if body != stripped and not hard_break:
            stats["lines with trailing spaces stripped"] += 1
        out.append(new + ("  " if hard_break and stripped else ""))
    return out


def unwrap(lines, stats):
    kinds = classify(lines)
    width = wrap_width(lines, kinds)
    out, out_kinds = [], []
    for line, kind in zip(lines, kinds):
        if (
            out
            and kind == "text"
            and out_kinds[-1] in ("text", "list")
            and can_join(out[-1], line, width)
        ):
            out[-1] = out[-1].rstrip() + " " + line.strip()
            stats["hard-wrapped lines joined"] += 1
        else:
            out.append(line)
            out_kinds.append(kind)
    return out


def squeeze_blank_lines(lines, stats):
    kinds = classify(lines)
    out = []
    for line, kind in zip(lines, kinds):
        if kind == "blank" and (not out or not out[-1].strip()):
            stats["extra blank lines removed"] += 1
            continue
        out.append(line)
    while out and not out[-1].strip():
        out.pop()
        stats["extra blank lines removed"] += 1
    return out


def repair(text, do_mojibake=True, do_unwrap=True):
    """Return (repaired_text, stats, mojibake_passes)."""
    stats = Counter()
    passes = []
    if do_mojibake:
        text, passes = best_mojibake_fix(text)
    text, art = strip_artifacts(text)
    stats.update(art)
    lines = text.split("\n")
    if lines[-1] == "":  # the file's own final newline is not an extra blank line
        lines.pop()
    lines = merge_lone_bullets(lines, stats)
    lines = clean_spaces(lines, stats)
    if do_unwrap:
        lines = unwrap(lines, stats)
    lines = squeeze_blank_lines(lines, stats)
    return "\n".join(lines) + "\n", stats, passes


def print_report(path, encoding, eol, stats, passes, text, changed, target, dry_run):
    print(f"File: {path}")
    print(f"Input encoding: {encoding}, line endings: {eol}")
    if encoding != "utf-8" or eol != "LF":
        print("Output: UTF-8 without BOM, LF line endings")
    for p in passes:
        print(
            f"Mojibake: text was {p['real']} bytes shown as {p['wrong']} "
            f"(badness {p['badness_before']} -> {p['badness_after']})"
        )
        print("| Found | Restored | Count |\n| --- | --- | --- |")
        for (old, new), n in p["mapping"].most_common(25):
            print(f"| {old} (U+{ord(old[0]):04X}) | {new} | {n} |")
        for run, n in p["unresolved"].most_common(10):
            print(f"  left unchanged (cannot be mapped): {run!r} x{n}")
    for label, n in stats.most_common():
        print(f"{label}: {n}")
    remaining = badness(text)
    if remaining:
        print(
            f"WARNING: suspicious characters remain after repair (score {remaining}, "
            f"U+FFFD x{text.count(chr(0xFFFD))}). Compare with the source before trusting the text."
        )
    natural, total = natural_share(text)
    if passes and total >= 5 and natural / total < 0.9:
        print(
            f"WARNING: only {natural}/{total} non-ASCII characters are common West-European "
            "letters or punctuation after the mojibake repair. The mapping may be wrong, or the "
            "text is in another script: check it against the source before keeping it."
        )
    if not changed:
        print("No change needed.")
    else:
        print(f"{'Would write' if dry_run else 'Written'}: {target}")


def main():
    setup_stdout()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("input")
    ap.add_argument("-o", "--output", help="write here instead of in place")
    ap.add_argument("--no-backup", action="store_true", help="in place, no FILE.orig")
    ap.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    ap.add_argument("--no-mojibake", action="store_true")
    ap.add_argument("--no-unwrap", action="store_true", help="keep hard-wrapped lines")
    args = ap.parse_args()

    path = Path(args.input)
    data = path.read_bytes()
    text, encoding = decode_bytes(data)
    text, eol = split_eol(text.lstrip("﻿"))

    new_text, stats, passes = repair(text, not args.no_mojibake, not args.no_unwrap)
    new_data = new_text.encode("utf-8")
    changed = new_data != data
    target = Path(args.output) if args.output else path

    if not args.dry_run:
        # Back up even when nothing changes: the hand edits that follow need a "before" copy.
        if not args.output and not args.no_backup:
            backup = path.with_name(path.name + ".orig")
            if backup.exists():
                print(f"Existing backup kept (not overwritten): {backup}")
            else:
                backup.write_bytes(data)
                print(f"Original saved: {backup}")
        if changed:
            target.write_bytes(new_data)

    print_report(path, encoding, eol, stats, passes, new_text, changed, target, args.dry_run)


if __name__ == "__main__":
    main()
