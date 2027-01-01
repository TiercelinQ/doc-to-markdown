#!/usr/bin/env python3
"""Check the request, convert with markitdown, repair what is mechanical, compare with the source.

Usage: prepare.py SOURCE --target-dir DIR --model summary|reading|decision|full [--reference DOC]

--reference gives the original document when SOURCE is a .md file to repair.
Prints a short summary. The last line, NEXT, says what to do.
Exit codes: 0 done, 2 bad request (nothing written), 3 conversion failed, 4 not repairable.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _common import badness, classify, decode_bytes, setup_stdout, split_eol  # noqa: E402
from checks import IMAGE, WORD, compare, signature, table_rows, write_review  # noqa: E402
from pdf_layout import drop_furniture, fix_lines, squash  # noqa: E402
from pdf_restore import join_hyphens, join_split_emphasis, restore  # noqa: E402
from repair_text import repair  # noqa: E402
from source_text import SPREADSHEETS, SUPPORTED, read_source  # noqa: E402

WORK_PREFIX = "doc-to-markdown-"
MAX_IMAGES = 12
MODELS = ("summary", "reading", "decision", "full")


def kebab(name):
    name = name.replace("œ", "oe").replace("Œ", "oe").replace("æ", "ae").replace("Æ", "ae").replace("ß", "ss")
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", name)
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "document"


def refuse(message):
    print(f"REFUSED {message}")
    sys.exit(2)


def is_secret(path):
    parts = [p.lower() for p in path.parts]
    return "secrets" in parts or parts[-1] == ".env" or parts[-1].startswith(".env.")


def render_sheets(sheets):
    out = []
    for name, rows in sheets:
        if name:
            out += [f"## {name}", ""]
        for i, row in enumerate(rows):
            out.append("| " + " | ".join(c.replace("|", "\\|") for c in row) + " |")
            if i == 0:
                out.append("|" + " --- |" * len(row))
        out.append("")
    return "\n".join(out)


def space_tables(text):
    """A line glued to a table is read as one of its rows: put a blank line between them."""
    out = []
    for line in text.split("\n"):
        if out and out[-1].strip() and line.strip() and line.lstrip().startswith("|") != out[-1].lstrip().startswith("|"):
            out.append("")
        out.append(line)
    return "\n".join(out)


def keep_line_breaks(text):
    """Lines still apart after the paragraphs were joined stay apart when Markdown is displayed."""
    lines = text.split("\n")
    kinds = classify(lines)
    for i in range(len(lines) - 1):
        end = lines[i].rstrip(" *")
        wrapped = len(end) > 60 and end[-1:].isalnum()  # a sentence cut before a capital letter
        if kinds[i] in ("text", "list") and kinds[i + 1] == "text" and not wrapped:
            lines[i] = lines[i].rstrip() + "  "
    return "\n".join(lines)


def pages_with_tables(src, text):
    """PDF pages with a ruled table, and for each table of the result the page that fits best."""
    texts = [squash(t) for t in src.page_texts]
    pages, block, previous = set(src.table_pages), [], 0
    for number, cells in [*table_rows(text), (0, [])]:
        if block and not 0 < number - previous <= 2:
            score = [sum(1 for c in block if c in page) for page in texts]
            pages.add(score.index(max(score)) + 1)
            block = []
        block += [squash(c) for c in cells if c]
        previous = number
    return sorted(pages)


def render_pages(source, pages, work):
    """Pictures of the pages with tables: a reviewer cannot always open a PDF page."""
    import pdfplumber

    with pdfplumber.open(source) as pdf:
        for number in pages[:MAX_IMAGES]:
            pdf.pages[number - 1].to_image(resolution=100).save(work / f"page-{number}.png")


def drop_dead_images(text):
    """markitdown does not extract images: a link to one that is not online leads nowhere."""
    count = 0

    def fix(match):
        nonlocal count
        if re.search(r"\]\(https?://", match.group(0)):
            return match.group(0)
        count += 1
        alt = " ".join(match.group(1).split())
        return "[image: " + alt.translate({91: "(", 93: ")"}) + "]" if alt else "[image]"

    return IMAGE.sub(fix, text), count


def convert(source, work):
    out = work / "raw.md"
    try:
        # cwd is the work folder: `python -m` would otherwise import modules from the caller's.
        res = subprocess.run([sys.executable, "-m", "markitdown", str(source), "-o", str(out)], cwd=work, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    except subprocess.TimeoutExpired:
        return None, "markitdown ran for more than 15 minutes"
    if res.returncode or not out.exists():
        return None, (res.stderr.strip().splitlines() or ["no output file"])[-1]
    return decode_bytes(out.read_bytes())[0], None


def main():
    setup_stdout()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("source")
    ap.add_argument("--target-dir", required=True)
    ap.add_argument("--model", required=True, choices=MODELS)
    ap.add_argument("--reference", help="original document, when SOURCE is a .md file")
    args = ap.parse_args()

    source, target_dir = Path(args.source).resolve(), Path(args.target_dir).resolve()
    reference = Path(args.reference).resolve() if args.reference else None
    for path in filter(None, (source, reference)):
        if is_secret(path):
            refuse(f"secret file, never read: {path}")
        if not path.is_file():
            refuse(f"source not found or not a file: {path}")
        if path.suffix.lower() not in SUPPORTED:
            refuse(f"unsupported format {path.suffix}: {' '.join(sorted(SUPPORTED))}")
    if not target_dir.is_dir():
        refuse(f"target folder does not exist: {target_dir}")

    ext = source.suffix.lower()
    name = kebab(source.stem) + ".md"
    target = target_dir / (name if args.model == "full" else f"{args.model}-{name}")
    done = []

    original = reference or (None if ext == ".md" else source)
    src = None
    if original:
        try:
            src = read_source(original)
        except Exception as error:  # any parser can fail on a damaged or protected file
            print(f"FAILED cannot read the source ({type(error).__name__}: {error})")
            sys.exit(3)
        if "NO_TEXT_LAYER" in src.notes:
            print(f"NOT_REPAIRABLE {src.size}, no text layer: scanned PDF, it needs OCR first")
            sys.exit(4)

    work = Path(tempfile.mkdtemp(prefix=WORK_PREFIX))  # only once the source is known to be readable
    if ext == ".md":
        text, encoding = decode_bytes(source.read_bytes())
        if encoding != "utf-8":
            done.append(f"encoding {encoding} -> utf-8")
    else:
        text, error = convert(source, work)
        if error:
            shutil.rmtree(work, ignore_errors=True)
            print(f"FAILED markitdown: {error}")
            sys.exit(3)
    text = split_eol(text.lstrip("\ufeff"))[0]

    unplaced, hyphens = [], []
    if ext in SPREADSHEETS:
        # markitdown rounds decimals, writes NaN in empty cells and expects commas in CSV files.
        expected = [signature(r) for r in src.rows]
        if [signature(c) for _, c in table_rows(text)] != expected or "NaN" in text:
            text = render_sheets(src.sheets)
            done.append("tables rebuilt from the source cells")
    else:
        if ext == ".pdf":
            text, spaces, tables = fix_lines(text, src.layout)
            text = drop_furniture(text, src.layout)
            done += [f"{n} {label}" for n, label in ((spaces, "lines with lost spaces restored"), (tables, "false tables turned back into text")) if n]
        if ext == ".pdf" and args.model == "full":
            text, headings, emphasis, unplaced = restore(src.layout, text)
            done.append(f"{headings} headings and {emphasis} emphasis runs restored from the PDF fonts")
        if ext in (".pdf", ".md"):
            text, hyphens = join_hyphens(text)
            if hyphens:
                done.append(f"{len(hyphens)} words cut at a line end joined")
        text = re.sub(r"(?<!!)\[[\s\u200b]*\]\((?:[^()]|\([^)]*\))*\)", "", text)  # links without text
        text, images = drop_dead_images(text)
        if images:
            done.append(f"{images} images not extracted, marked [image]")
        text, stats, passes = repair(text)
        text = space_tables(join_split_emphasis(text))
        if ext == ".pdf":
            text = keep_line_breaks(text)
        done += [f"{label}: {n}" for label, n in stats.most_common() if "blank" not in label and "trailing" not in label]
        done += [f"accents restored ({p['real']} shown as {p['wrong']})" for p in passes]

    result = work / "result.md"
    result.write_text(text, encoding="utf-8", newline="\n")
    (work / "start.md").write_text(text, encoding="utf-8", newline="\n")
    if src:
        (work / "source.txt").write_text(src.text, encoding="utf-8", newline="\n")
        (work / "rows.json").write_text(json.dumps(src.rows, ensure_ascii=False), encoding="utf-8")
    table_pages = pages_with_tables(src, text) if src and src.page_texts else []
    if table_pages:
        render_pages(original, table_pages, work)
    state = {
        "work": str(work), "source": str(original or source), "ext": original.suffix.lower() if original else ext,
        "mode": args.model, "target": str(target), "round": 1, "has_source": bool(src),
        "size": src.size if src else "", "notes": src.notes if src else ["no original document: words cannot be compared"],
        "table_pages": table_pages, "unplaced": unplaced, "hyphens": hyphens,
        "source_badness": badness(src.text) if src else 0,
    }
    summary, items, reasons = compare(state, result)
    review = write_review(state, summary, items, reasons, result) if reasons else None
    (work / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"work: {work}")
    print(f"source: {source.name}, {state['size'] or ext}, {len(WORD.findall(text))} words converted, {len(text)} characters")
    print(f"target: {target}{'  ALREADY EXISTS' if target.exists() else ''}")
    for line in done:
        print(f"repaired: {line}")
    for line in state["notes"]:
        print(f"note: {line}")
    for line in reasons:
        print(f"doubt: {line}")
    print(f"NEXT review {review}" if review else "NEXT clean, no review needed")


if __name__ == "__main__":
    main()
