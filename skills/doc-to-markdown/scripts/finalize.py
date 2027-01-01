#!/usr/bin/env python3
"""Check the final text, write it to the target folder and delete the work folder.

Usage: finalize.py WORK_DIR [--overwrite] [--name NAME.md]
       finalize.py WORK_DIR --discard    delete the work folder, write nothing
Takes sheet.md for a one-page model, result.md for the full document.
Sheets are written in the user's language, so their sections are counted, not matched by title.
Exit codes: 0 written, 2 refused (nothing written, the work folder is kept).
"""

import argparse
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _common import setup_stdout  # noqa: E402
from checks import WORD  # noqa: E402
from prepare import WORK_PREFIX, kebab, refuse  # noqa: E402

MAX_WORDS = 450
SECTIONS = {"summary": 4, "reading": 3, "decision": 4}  # number of "## " headings per model

# HTML that can load something by itself: embedding tags, and any tag with a background or a CSS image.
LOADS = re.compile(
    r"<(?=(?:img|image|use|svg|link|base|meta|style|script|video|audio|source|track|iframe|frame|embed|object|input)\b"
    r"|[a-z][^>]{0,500}[\s/\"'](?:background\s*=|style\s*=[^>]{0,500}(?:url|image|\\)))",
    re.I,
)


def disarm(text):
    """Keep every word, but let nothing load from a server when the file is displayed.

    An image becomes a link after a "!", and an embedding HTML tag is shown as text.
    """
    def image(match):
        slashes, empty = match.groups()
        escape = "" if len(slashes) % 2 else "\\"  # an odd number already escapes the "!"
        return slashes + escape + "![" + ("image](" if empty else "")

    return LOADS.sub("&lt;", re.sub(r"(\\*)!\[(\]\()?", image, text))


def numbers(text):
    """Numbers without their separators, so that 1 234,5 and 1,234.5 are the same."""
    found = re.findall(r"\d+(?:[.,\u00a0\u202f ]\d{3})*(?:[.,]\d+)?", text)
    return {re.sub(r"\D", "", n).lstrip("0") for n in found}


def delete_work(work):
    """Only a folder made by prepare.py, directly in the temporary folder, is deleted."""
    if work.name.startswith(WORK_PREFIX) and work.parent == Path(tempfile.gettempdir()).resolve():
        shutil.rmtree(work)
        print("work folder deleted")


def main():
    setup_stdout()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("work")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--name", help="other file name, when the target exists and must be kept")
    ap.add_argument("--discard", action="store_true", help="delete the work folder without writing")
    args = ap.parse_args()
    work = Path(args.work).resolve()
    if not (work / "state.json").is_file():
        refuse(f"no state.json in {work}")
    if args.discard:
        delete_work(work)
        return
    state = json.loads((work / "state.json").read_text(encoding="utf-8"))
    target = Path(state["target"])
    if args.name:
        target = target.with_name(kebab(re.sub(r"\.md$", "", args.name)) + ".md")
    if target.exists() and not args.overwrite:
        refuse(f"target already exists: {target}")

    full = state["mode"] == "full"
    final = work / ("result.md" if full else "sheet.md")
    if not final.is_file() or not final.read_text(encoding="utf-8").strip():
        refuse(f"missing or empty: {final}")
    text = final.read_text(encoding="utf-8")
    words = len(WORD.findall(text))
    warnings = []
    if not full:
        if words > MAX_WORDS:
            refuse(f"{words} words, the limit is {MAX_WORDS}: shorten {final}")
        found, expected = len(re.findall(r"^## \S", text, re.M)), SECTIONS[state["mode"]]
        if found != expected:
            refuse(f"{found} sections, the {state['mode']} model has {expected}: fix {final}")
        body = re.sub(r"^>.*$", "", text, count=1, flags=re.M)  # the first quote names the source
        unknown = sorted(numbers(body) - numbers((work / "result.md").read_text(encoding="utf-8")) - {""})
        if unknown:
            warnings.append(f"numbers not found as such in the document: {', '.join(unknown)}")

    target.write_text(disarm(text), encoding="utf-8", newline="\n")
    print(f"written: {target} ({target.stat().st_size} bytes, {words} words)")
    for line in warnings:
        print(f"WARNING {line}")
    if warnings:  # result.md is needed to check them
        print(f"work folder kept: {work}")
    else:
        delete_work(work)


if __name__ == "__main__":
    main()
