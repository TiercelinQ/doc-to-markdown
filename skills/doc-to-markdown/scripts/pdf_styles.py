#!/usr/bin/env python3
"""List heading and emphasis candidates of a PDF from its fonts (size, bold, italic).

Lines set larger than the body text are heading candidates, the largest size giving `#`.
Bold or italic runs are emphasis candidates. Body lines without style are omitted.
Read-only. Line numbers count text lines on each page, from 1.

Needs the `pdfplumber` package (installed with markitdown[pdf]); exit code 2 without it.

Usage: pdf_styles.py SOURCE.pdf [--pages A-B]
"""

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _common import setup_stdout  # noqa: E402

_BOLD = re.compile(r"bold|black|heavy|demi", re.I)
_ITALIC = re.compile(r"italic|oblique", re.I)
_MARKS = {"b": "**", "i": "*", "bi": "***"}
MAX_LEVELS = 3
MIN_STEP = 1.0  # points above the body size to count as a heading
GAP_RATIO = 0.15  # gap between glyphs, relative to font size, that counts as a space


def style(ch):
    font = ch.get("fontname", "")
    return ("b" if _BOLD.search(font) else "") + ("i" if _ITALIC.search(font) else "")


def runs(chars):
    # Consecutive characters sharing a style, as (style, text). PDFs often omit space
    # glyphs, so a gap wider than GAP_RATIO times the font size becomes a space.
    out = []
    prev = None
    for ch in chars:
        text = ch["text"]
        if prev is not None and ch["x0"] - prev["x1"] > ch["size"] * GAP_RATIO and not text.isspace():
            text = " " + text
        s = style(ch) if not ch["text"].isspace() else (out[-1][0] if out else "")
        if out and out[-1][0] == s:
            out[-1][1].append(text)
        else:
            out.append((s, [text]))
        prev = ch
    return [(s, "".join(t).strip()) for s, t in out if "".join(t).strip()]


def page_range(spec, count):
    if not spec:
        return range(count)
    first, _, last = spec.partition("-")
    return range(int(first) - 1, min(int(last or first), count))


def main():
    setup_stdout()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("source")
    ap.add_argument("--pages", help="page range, e.g. 2-5 or 3")
    args = ap.parse_args()
    try:
        import pdfplumber
    except ImportError:
        print("pdfplumber not installed: read the PDF pages instead, or pip install pdfplumber", file=sys.stderr)
        sys.exit(2)

    with pdfplumber.open(args.source) as pdf:
        pages = [(n + 1, pdf.pages[n].extract_text_lines(return_chars=True, x_tolerance_ratio=GAP_RATIO)) for n in page_range(args.pages, len(pdf.pages))]

    sizes = Counter(round(ch["size"], 1) for _, lines in pages for ln in lines for ch in ln["chars"] if not ch["text"].isspace())
    if not sizes:
        print("No text layer: the PDF is probably scanned.")
        return
    body, body_count = sizes.most_common(1)[0]
    line_size = lambda ln: Counter(round(ch["size"], 1) for ch in ln["chars"]).most_common(1)[0][0]  # noqa: E731
    big = sorted({line_size(ln) for _, lines in pages for ln in lines if line_size(ln) >= body + MIN_STEP}, reverse=True)
    level = {size: "#" * min(i + 1, MAX_LEVELS) for i, size in enumerate(big)}

    print(f"Body text: {body} pt ({body_count * 100 // sum(sizes.values())}% of characters).", end=" ")
    print("Heading sizes: " + (", ".join(f"{s} pt -> {level[s]}" for s in big) if big else "none") + ".")
    for page, lines in pages:
        for n, ln in enumerate(lines, 1):
            size = line_size(ln)
            if size in level:
                print(f"p{page} l{n}  {level[size]}  {ln['text']}")
                continue
            parts = runs(ln["chars"])
            for s, text in parts:
                if s:
                    where = "" if len(parts) == 1 else f'  (in: "{ln["text"][:70]}")'
                    print(f"p{page} l{n}  {_MARKS[s]}  {text}{where}")


if __name__ == "__main__":
    main()
