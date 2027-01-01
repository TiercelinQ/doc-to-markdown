"""Use the position and size of PDF lines to undo what markitdown's text extraction breaks."""

import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from pdf_styles import GAP_RATIO, runs  # noqa: E402

COLUMN_GAP = 3.0  # a blank this wide, in font sizes, separates two blocks of the same line
PROSE_GAP = 1.2  # below this, the blanks of a line are only spaces between words
EDGE = 0.08  # share of the page height where headers and footers are


def squash(text):
    return re.sub(r"\s+", "", text)


@dataclass
class Line:
    page: int
    top: float
    share: float  # top / page height
    size: float
    gap: float  # widest blank, in font sizes
    text: str
    parts: list  # text cut at each COLUMN_GAP
    styled: list  # [(style, text)] for bold and italic runs


@dataclass
class Layout:
    pages: list = field(default_factory=list)  # lines of each page
    body: float = 0.0
    furniture: list = field(default_factory=list)  # Line objects: headers, footers, page numbers
    glued_numbers: dict = field(default_factory=dict)  # squashed line -> (text, page number at its end)


def read_line(page_number, height, raw):
    chars = [c for c in raw["chars"] if not c["text"].isspace()]
    if not chars:
        return None
    gaps = [(b["x0"] - a["x1"]) / max(b["size"], 1) for a, b in zip(chars, chars[1:])]
    parts, current = [], [raw["chars"][0]]
    for a, b in zip(raw["chars"], raw["chars"][1:]):
        if not b["text"].isspace() and not a["text"].isspace() and (b["x0"] - a["x1"]) / max(b["size"], 1) > COLUMN_GAP:
            parts.append(current)
            current = []
        current.append(b)
    parts.append(current)
    joined = [" ".join(t for _, t in runs(p)) for p in parts]
    return Line(
        page_number, raw["top"], raw["top"] / height,
        Counter(round(c["size"], 1) for c in chars).most_common(1)[0][0],
        max(gaps, default=0), " ".join(raw["text"].split()),
        [" ".join(p.split()) for p in joined if p.strip()], [(s, t) for s, t in runs(raw["chars"]) if s],
    )


def find_furniture(pages):
    """Running headers, footers and page numbers: same height and size on most pages, near an edge."""
    edges = [(ln, max(x.size for x in page)) for page in pages for ln in {id(x): x for x in page[:2] + page[-2:]}.values() if not EDGE < ln.share < 1 - EDGE]

    def slot(line):
        return round(line.top / 3), line.size

    def shape(line):
        return re.sub(r"\d+", "#", squash(line.text))

    limit = max(3, len(pages) * 0.5)
    slots = Counter(k for k in {(slot(ln), ln.page) for ln, _ in edges})
    slots = Counter(s for s, _ in slots)
    shapes = Counter(s for s, _ in {(shape(ln), ln.page) for ln, _ in edges})
    # A line that changes from page to page is a header only if the page has a larger title:
    # otherwise it may be the title itself, as in exported slides.
    found = [ln for ln, largest in edges if shapes[shape(ln)] >= limit or (slots[slot(ln)] >= limit and ln.size < largest and len(ln.text) <= 60)]
    # A header that is not on most pages and that the document says nowhere else keeps its first copy.
    hidden = {id(ln) for ln in found}
    rest = "\n".join(squash(ln.text) for page in pages for ln in page if id(ln) not in hidden)
    furniture = []
    for ln in found:
        key = squash(ln.text)
        page_number = not re.search(r"[^\W\d_]", key) or re.fullmatch(r"[ivxlc]+", key, re.I)
        if shapes[shape(ln)] >= limit or page_number or key in rest:
            furniture.append(ln)
        else:
            rest += "\n" + key
    return furniture


def read_layout(pdf):
    layout = Layout()
    sizes = Counter()
    for number, page in enumerate(pdf.pages, 1):
        raw = page.extract_text_lines(return_chars=True, x_tolerance_ratio=GAP_RATIO)
        lines = [ln for ln in (read_line(number, page.height, r) for r in raw) if ln]
        layout.pages.append(lines)
        for ln in lines:
            sizes[ln.size] += len(squash(ln.text))
    layout.body = sizes.most_common(1)[0][0] if sizes else 0.0
    found = find_furniture([p for p in layout.pages if p])
    layout.furniture = found
    numbers = {ln.page: int(ln.text) for ln in found if re.fullmatch(r"\d{1,4}", ln.text)}
    shifts = Counter(value - page for page, value in numbers.items())
    if shifts:
        shift = shifts.most_common(1)[0][0]
        for page, lines in enumerate(layout.pages, 1):
            last = lines[-1] if lines else None
            if page not in numbers and last and len(last.parts) > 1 and last.parts[-1] == str(page + shift):
                layout.glued_numbers[squash(last.text)] = (" ".join(last.parts[:-1]), last.parts[-1])
    return layout


def drop_furniture(text, layout):
    """Remove headers, footers and page numbers, but not a title that has the same words.

    The n-th copy of a line in `text` is the n-th copy in the PDF.
    """
    hidden = {id(ln) for ln in layout.furniture}
    copies = {}
    for page in layout.pages:
        for ln in page:
            key = squash(ln.text)
            copies.setdefault(key, []).append(id(ln) in hidden)
            if key in layout.glued_numbers:
                copies.setdefault(layout.glued_numbers[key][1], []).append(True)
    lines = text.split("\n")
    present = Counter(squash(line) for line in lines)
    for key, flags in copies.items():
        # A title set on two lines can be on one line in `text`: that copy is not there to count.
        for _ in range(len(flags) - present[key]):
            if False in flags:
                flags.remove(False)
    out = []
    for line in lines:
        left = copies.get(squash(line))
        if left and left.pop(0):
            continue
        out.append(line)
    return "\n".join(out)


def fix_lines(text, layout):
    """Restore lost spaces and turn false tables back into text. Return (text, spaces, tables)."""
    by_key = {}
    for page in layout.pages:
        for ln in page:
            by_key.setdefault(squash(ln.text), ln)
    out, block = [], []
    spaces = tables = 0

    def flush():
        nonlocal tables
        rows = [r for r in block if not re.fullmatch(r"[\s|:-]+", r)]
        found = [by_key.get(squash(re.sub(r"(?<!\\)\|", "", r).replace("\\|", "|"))) for r in rows]
        if rows and all(ln and ln.gap < PROSE_GAP for ln in found):
            out.extend(ln.text for ln in found)
            tables += 1
        else:
            out.extend(block)
        block.clear()

    for line in text.split("\n"):
        if line.lstrip().startswith("|"):
            block.append(line)
            continue
        flush()
        key = squash(line)
        if key in layout.glued_numbers:
            out.extend(layout.glued_numbers[key])
            continue
        known = by_key.get(key)
        if known and line.strip() != known.text and " ".join(line.split()) != known.text:
            line = known.text
            spaces += 1
        out.append(line)
    flush()
    # "1." alone on its line belongs to the text below.
    return re.sub(r"^(\d{1,2}[.)])[ \t]*\n(?=\S)", r"\1 ", "\n".join(out), flags=re.M), spaces, tables
