#!/usr/bin/env python3
"""Read-only diagnosis of a Markdown/text file produced by a document conversion.

Reports encoding, mojibake, unrecoverable characters, spacing, hard wraps, list and
structure problems, with 1-based line numbers. Nothing is modified.

Usage: diagnose.py FILE [--json]
"""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _common import (  # noqa: E402
    LIGATURES,
    LIST_RE,
    SOFT_HYPHEN,
    SPACES_RE,
    TERMINAL,
    _CONT_START,
    best_mojibake_fix,
    can_join,
    classify,
    decode_bytes,
    setup_stdout,
    split_eol,
    wrap_width,
)

_LONE_MARKER = re.compile(r"^\s*[-*+•●▪◦·]\s*$")
_EMPHASIS = re.compile(r"(\*\*[^*\n]+\*\*|(?<!\*)\*[^*\s][^*\n]*\*(?!\*))")


def first(items, n=12):
    return items[:n] + (["..."] if len(items) > n else [])


def analyse(path):
    data = Path(path).read_bytes()
    text, encoding = decode_bytes(data)
    text, eol = split_eol(text.lstrip("﻿"))
    lines = text.split("\n")
    kinds = classify(lines)
    n = lambda i: i + 1  # noqa: E731  (1-based line numbers)

    r = {"file": str(path), "encoding": encoding, "eol": eol}
    r["characters"], r["lines"] = len(text), len(lines)

    _, passes = best_mojibake_fix(text)
    r["mojibake"] = [
        {
            "real": p["real"],
            "wrong": p["wrong"],
            "badness_before": p["badness_before"],
            "badness_after": p["badness_after"],
            "mapping": [
                {"found": o, "restored": nw, "count": c}
                for (o, nw), c in p["mapping"].most_common(25)
            ],
            "unresolved": [f"{k!r} x{v}" for k, v in p["unresolved"].most_common(10)],
        }
        for p in passes
    ]

    r["replacement_chars"] = {
        "count": text.count("�"),
        "contexts": [
            text[max(0, m.start() - 25): m.end() + 25].replace("\n", " ")
            for m in list(re.finditer("�", text))[:5]
        ],
    }

    code_ok = [i for i, k in enumerate(kinds) if k not in ("code", "fence", "table")]
    r["spacing"] = {
        "lines_with_space_runs": first([n(i) for i in code_ok if SPACES_RE.search(lines[i].strip())]),
        "lines_with_trailing_spaces": sum(1 for i in code_ok if lines[i] != lines[i].rstrip()),
        "nbsp": text.count(" "),
        "tabs": text.count("\t"),
        "soft_hyphens": text.count(SOFT_HYPHEN),
        "ligatures": sum(text.count(c) for c in LIGATURES),
    }

    blank_runs = sum(
        1 for i in range(1, len(lines)) if kinds[i] == kinds[i - 1] == "blank"
    )
    r["blank_lines"] = {
        "consecutive_extra": blank_runs,
        "leading": len(lines) - len("\n".join(lines).lstrip("\n").split("\n")),
        "trailing": len(text) - len(text.rstrip("\n")),
    }

    width = wrap_width(lines, kinds)
    joins, ambiguous, hyphen = [], [], []
    for i in range(len(lines) - 1):
        if kinds[i] in ("text", "list") and kinds[i + 1] == "text":
            p, nx = lines[i].rstrip(), lines[i + 1].strip()
            if can_join(lines[i], lines[i + 1], width):
                joins.append(n(i))
            elif p and p.endswith("-") and len(p) > 1 and p[-2].isalpha() and _CONT_START.match(nx):
                hyphen.append(n(i))
            elif p and len(p) >= 0.8 * width and p[-1] not in TERMINAL and nx[:1].isupper():
                ambiguous.append(n(i))
    r["wrapping"] = {
        "typical_width": width,
        "probable_hard_wraps": len(joins),
        "lines": first(joins),
        "hyphenation_candidates": first(hyphen),
        "ambiguous_breaks": first(ambiguous),
    }

    r["lists"] = {
        "lone_markers": first([n(i) for i, l in enumerate(lines) if kinds[i] == "list" and _LONE_MARKER.match(l)]),
        "unicode_bullets": sum(1 for i, l in enumerate(lines) if kinds[i] == "list" and l.lstrip()[:1] in "•●▪◦·"),
        "list_items": sum(1 for k in kinds if k == "list"),
    }

    heading_candidates = []
    for i, line in enumerate(lines):
        s = line.strip()
        if (
            kinds[i] == "text"
            and len(s) <= 90
            and (i == 0 or kinds[i - 1] == "blank")
            and (s[-1] not in ".;," or s.endswith("..."))
            and i + 1 < len(lines)
            and kinds[i + 1] in ("text", "blank", "list")
        ):
            heading_candidates.append(n(i))
    r["structure"] = {
        "headings": kinds.count("heading"),
        "emphasis_spans": len(_EMPHASIS.findall(text)),
        "table_lines": kinds.count("table"),
        "code_fences": kinds.count("fence") // 2,
        "heading_candidates": first(heading_candidates, 15),
    }

    counts = Counter(l.strip() for i, l in enumerate(lines) if kinds[i] == "text" and 0 < len(l.strip()) <= 80)
    r["page_artifacts"] = {
        "repeated_short_lines": [f"{k!r} x{v}" for k, v in counts.most_common(5) if v >= 3],
        "number_only_lines": first([n(i) for i, l in enumerate(lines) if re.fullmatch(r"\s*(page\s*)?\d{1,4}(\s*/\s*\d{1,4})?\s*", l, re.I)]),
    }
    return r


def render(r):
    out = [f"File: {r['file']}", f"Encoding: {r['encoding']}, line endings: {r['eol']}, {r['characters']} chars, {r['lines']} lines"]
    if not r["mojibake"]:
        out.append("Mojibake: none detected")
    for p in r["mojibake"]:
        out.append(
            f"Mojibake: probably {p['real']} bytes shown as {p['wrong']} "
            f"(badness {p['badness_before']} -> {p['badness_after']} if reversed)"
        )
        for m in p["mapping"]:
            out.append(f"  {m['found']!r} (U+{ord(m['found'][0]):04X}) -> {m['restored']!r}  x{m['count']}")
        for u in p["unresolved"]:
            out.append(f"  cannot be mapped: {u}")
    rc = r["replacement_chars"]
    if rc["count"]:
        out.append(f"Unrecoverable characters (U+FFFD): {rc['count']}. Needs the source document. Contexts:")
        out += [f"  ...{c}..." for c in rc["contexts"]]
    s = r["spacing"]
    out.append(
        f"Spacing: space runs on lines {s['lines_with_space_runs']}; trailing spaces on {s['lines_with_trailing_spaces']} lines; "
        f"nbsp {s['nbsp']}, tabs {s['tabs']}, soft hyphens {s['soft_hyphens']}, ligatures {s['ligatures']}"
    )
    b = r["blank_lines"]
    out.append(f"Blank lines: {b['consecutive_extra']} extra consecutive, {b['leading']} leading, {b['trailing']} trailing")
    w = r["wrapping"]
    out.append(f"Wrapping: typical line width {w['typical_width']}, {w['probable_hard_wraps']} probable hard wraps at lines {w['lines']}")
    if w["hyphenation_candidates"]:
        out.append(f"  hyphenation candidates (verify against source) at lines {w['hyphenation_candidates']}")
    if w["ambiguous_breaks"]:
        out.append(f"  ambiguous breaks (long line, no final punctuation, next starts uppercase) at lines {w['ambiguous_breaks']}")
    li = r["lists"]
    out.append(f"Lists: {li['list_items']} items, lone markers at lines {li['lone_markers']}, Unicode bullets {li['unicode_bullets']}")
    st = r["structure"]
    out.append(
        f"Structure: {st['headings']} headings, {st['emphasis_spans']} emphasis spans, {st['table_lines']} table lines, "
        f"{st['code_fences']} code blocks; heading candidates at lines {st['heading_candidates']}"
    )
    pa = r["page_artifacts"]
    if pa["repeated_short_lines"] or pa["number_only_lines"]:
        out.append(f"Page artifacts? repeated lines {pa['repeated_short_lines']}; number-only lines {pa['number_only_lines']}")
    return "\n".join(out)


def main():
    setup_stdout()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("file")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    report = analyse(args.file)
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render(report))


if __name__ == "__main__":
    main()
