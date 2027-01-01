#!/usr/bin/env python3
"""Check that a repaired Markdown file kept the exact words of a reference text.

Both sides are reduced to plain words (Markdown syntax removed, whitespace and
Unicode normalized) and compared word by word. Exit code 0 when identical, 1 when not.

The reference can be:
  - a PDF (needs `pdftotext` on PATH, or else the `pdfplumber` package),
  - a text/Markdown file (any encoding, mojibake is NOT repaired for it),
  - the mechanical stage of the same file, rebuilt in memory from the backup
    with --orig FILE.orig: proves that the structure work (headings, lists,
    emphasis) did not touch the words.

Usage: check_fidelity.py RESULT [--reference REF] [--orig FILE.orig [--no-unwrap]] [--loose] [--max-diffs N]
  At least one of --reference and --orig. Exit code 0 only when every comparison is identical.
  --loose  treat typographic and straight quotes/apostrophes/dashes as equal
"""

import argparse
import difflib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _common import decode_bytes, setup_stdout, split_eol  # noqa: E402
from repair_text import repair  # noqa: E402

_FENCE = re.compile(r"^\s*(```|~~~)")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_HR = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
_LOOSE = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "«": '"', "»": '"', "–": "-", "—": "-", "…": "..."})


def plain_text(md, loose=False):
    out = []
    for line in md.split("\n"):
        if _FENCE.match(line) or _HR.match(line):
            continue
        if "|" in line and _TABLE_SEP.match(line):
            continue
        line = re.sub(r"^\s{0,3}#{1,6}(\s+|$)", "", line)
        line = re.sub(r"^\s*>+\s?", "", line)
        line = re.sub(r"^\s*([-*+•●▪◦·]|\d{1,3}[.)])(\s+|$)", "", line)
        out.append(line)
    t = "\n".join(out)
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"<[^>\n]+>", " ", t)
    t = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|<>])", r"\1", t)
    t = re.sub(r"\*+|(?<![\w])_+|_+(?![\w])|`", "", t)
    t = t.replace("|", " ").replace("­", "")
    t = unicodedata.normalize("NFC", t)
    if loose:
        t = t.translate(_LOOSE)
    return t.split()


def find_pdftotext():
    """Path of pdftotext, or None. On Windows the lookup can start with the current folder,
    which may hold a planted file: only an absolute path outside that folder is accepted."""
    exe = shutil.which("pdftotext")
    if exe and os.path.isabs(exe) and Path(exe).resolve().parent != Path.cwd().resolve():
        return exe
    return None


def read_reference(ref):
    path = Path(ref)
    if path.suffix.lower() == ".pdf":
        exe = find_pdftotext()
        if not exe:
            return pdfplumber_text(path)
        # pdftotext builds can choke on accented paths: hand it an ASCII-named copy
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "source.pdf"
            shutil.copyfile(path, copy)
            res = subprocess.run([exe, "-enc", "UTF-8", str(copy), "-"], capture_output=True, check=True)
        text = res.stdout.decode("utf-8", errors="replace")
    else:
        text, _ = decode_bytes(path.read_bytes())
    return split_eol(text.lstrip("﻿"))[0].replace("\x0c", "\n")


def pdfplumber_text(path):
    # Fallback when pdftotext is missing: pdfplumber comes with markitdown[pdf].
    try:
        import pdfplumber
    except ImportError:
        sys.exit("Neither pdftotext nor pdfplumber found: pass a text export of the PDF as --reference")
    # The default x_tolerance glues words in tightly set PDFs; a size-relative gap does not.
    with pdfplumber.open(path) as pdf:
        return "\n".join(page.extract_text(x_tolerance_ratio=0.15) or "" for page in pdf.pages)


def mechanical_stage(orig, unwrap):
    # Same steps as repair_text.py, kept in memory.
    text, _ = decode_bytes(Path(orig).read_bytes())
    return repair(split_eol(text.lstrip("﻿"))[0], True, unwrap)[0]


def compare(label, ref, res, max_diffs):
    if res == ref:
        print(f"{label} IDENTICAL: {len(res)} words match the reference.")
        return True
    shown = 0
    sm = difflib.SequenceMatcher(None, ref, res, autojunk=False)
    diffs = [op for op in sm.get_opcodes() if op[0] != "equal"]
    print(f"{label} DIFFERENT: {len(diffs)} differences ({len(ref)} reference words, {len(res)} result words).")
    for tag, i1, i2, j1, j2 in diffs:
        if shown >= max_diffs:
            print("...")
            break
        ctx = " ".join(ref[max(0, i1 - 4): i1])
        print(f"- after '{ctx}': reference {' '.join(ref[i1:i2])!r} | result {' '.join(res[j1:j2])!r}")
        shown += 1
    return False


def main():
    setup_stdout()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("result")
    ap.add_argument("--reference", help="source document (PDF) or text export")
    ap.add_argument("--orig", help="backup written by repair_text.py, compared after mechanical repair")
    ap.add_argument("--no-unwrap", action="store_true", help="with --orig, when repair_text.py ran with --no-unwrap")
    ap.add_argument("--loose", action="store_true")
    ap.add_argument("--max-diffs", type=int, default=40)
    args = ap.parse_args()
    if not args.reference and not args.orig:
        ap.error("give --reference, --orig, or both")

    res_text, _ = decode_bytes(Path(args.result).read_bytes())
    res = plain_text(split_eol(res_text.lstrip("﻿"))[0], args.loose)

    ok = True
    if args.reference:
        ok &= compare("[source]", plain_text(read_reference(args.reference), args.loose), res, args.max_diffs)
    if args.orig:
        ok &= compare("[stage]", plain_text(mechanical_stage(args.orig, not args.no_unwrap), args.loose), res, args.max_diffs)
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
