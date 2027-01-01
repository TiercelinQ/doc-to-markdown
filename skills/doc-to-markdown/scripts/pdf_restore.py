"""Put back the headings and the bold or italic of a PDF, from its fonts, on the raw conversion."""

import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from pdf_styles import _MARKS, MAX_LEVELS, MIN_STEP  # noqa: E402

LARGER = 1.15  # size of a heading that is not bold, relative to the body text


def squash(text):
    return re.sub(r"[\s*#|]+", "", text)


def styled_lines(layout):
    """[(Line, heading level or 0)] for the lines with a heading size or a style."""
    def is_heading(line):
        bold = squash("".join(t for s, t in line.styled if "b" in s)) == squash(line.text)
        larger = line.size >= layout.body * LARGER or (bold and line.size >= layout.body + MIN_STEP)
        return larger and len(line.text) <= 120 and not re.search(r"[.,;:]$", line.text)

    hidden = {id(ln) for ln in layout.furniture}
    lines = [ln for page in layout.pages for ln in page if id(ln) not in hidden]
    headings = [
        ln for before, ln, after in zip([None, *lines], lines, [*lines[1:], None])
        if is_heading(ln)
        and not (before and follows(before, ln) and not is_heading(before))
        and not (after and after.page == ln.page and 0 < after.top - ln.top < 1.6 * ln.size and after.text[0].islower() and not is_heading(after))
    ]
    # Three lines or more of the same size set close together are a block of text, not a heading.
    blocks = []
    for ln in headings:
        last = blocks[-1][-1] if blocks else None
        if last and follows(last, ln):
            blocks[-1].append(ln)
        else:
            blocks.append([ln])
    headings = [ln for block in blocks if len(block) < 3 for ln in block]
    big = sorted({ln.size for ln in headings}, reverse=True)
    level = {id(ln): min(big.index(ln.size) + 1, MAX_LEVELS) for ln in headings}
    return [(ln, level.get(id(ln), 0)) for ln in lines if id(ln) in level or ln.styled]


def follows(a, b):
    """Whether `b` is the next line of the same text block as `a`."""
    return a.page == b.page and a.size == b.size and 0.8 * a.size < b.top - a.top < 1.6 * a.size


def restore(layout, text):
    """Return (new text, headings placed, emphasis placed, what was not placed)."""
    lines = text.split("\n")
    where = {}
    for i, line in enumerate(lines):
        if line.strip() and not line.lstrip().startswith("|"):
            where.setdefault(squash(line), []).append(i)
    found = styled_lines(layout)
    def split_heading(key):
        """A heading such as '1 Introduction' can be on two or three lines of the conversion."""
        filled = [i for i, line in enumerate(lines) if line.strip()]
        for at in range(len(filled)):
            for size in (2, 3):
                group = filled[at: at + size]
                if len(group) == size and squash("".join(lines[i] for i in group)) == key:
                    lines[group[0]] = " ".join(lines[i].strip() for i in group)
                    for i in group[1:]:
                        lines[i] = ""
                    return group[0]
        return None

    headings = emphasis = 0
    unplaced, last = [], None
    for ln, level in found:
        key = squash(ln.text)
        if not key:
            continue
        if not where.get(key):
            i = split_heading(key) if level else None
            if i is None:
                unplaced.append(f"page {ln.page}: {'#' * level if level else 'emphasis'} {ln.text}")
                continue
            where[key] = [i]
        i = where[key].pop(0)
        if level:
            if last and len(ln.parts) == 1 and follows(last[0], ln) and not any(x.strip() for x in lines[last[1] + 1: i]):
                lines[last[1]] += " " + lines[i].strip()  # a heading set on two lines
                lines[i] = ""
                last = (ln, last[1])
            else:
                # Titles side by side are separate headings.
                lines[i] = "\n\n".join(f"{'#' * level} {part}" for part in ln.parts)
                last = (ln, i) if len(ln.parts) == 1 else None
                headings += len(ln.parts)
            continue
        for style, run in ln.styled:
            if not re.search(r"\w", run):
                continue
            pattern = r"\s*".join(re.escape(w) for w in run.split())
            new, count = re.subn(rf"(?<![\w*]){pattern}(?![\w*])", lambda m: f"{_MARKS[style]}{m.group(0)}{_MARKS[style]}", lines[i], count=1)
            if count:
                lines[i] = new
                emphasis += 1
            else:
                unplaced.append(f"page {ln.page}: {_MARKS[style]} {run}")
    # An emphasis that goes on in lowercase on the next line is one run.
    for i in range(len(lines) - 1):
        end, start = re.search(r"(?<=[^\s*])(\*{1,3})$", lines[i].rstrip()), re.match(r"(\*{1,3})(?=[^\W\d_A-ZÀ-Þ])", lines[i + 1])
        if end and start and end.group(1) == start.group(1):
            lines[i] = lines[i].rstrip()[: -len(end.group(1))]
            lines[i + 1] = lines[i + 1][len(start.group(1)):]
    lines = "\n".join(lines).split("\n")
    # The same title repeated in another size keeps one level, the highest.
    best = {}
    for line in lines:
        if line.startswith("#"):
            marks, title = line.split(" ", 1)
            best[title] = min(best.get(title, 9), len(marks))
    lines = ["#" * best[ln.split(" ", 1)[1]] + " " + ln.split(" ", 1)[1] if ln.startswith("#") else ln for ln in lines]
    spaced = []
    for line in lines:
        if line.startswith("#") and spaced and spaced[-1].strip():
            spaced.append("")
        spaced.append(line)
        if line.startswith("#"):
            spaced.append("")
    return "\n".join(spaced), headings, emphasis, unplaced


# Second part of French compounds that always keep their hyphen: dit-il, celui-ci, là-bas...
SUFFIXES = set("je tu il elle on nous vous ils elles ce ci là même mêmes moi toi lui leur t en y bas haut dessus dessous".split())


def join_hyphens(text):
    """Join words cut at a line end. Return (new text, ["infor+mation = information", ...]).

    The hyphen stays when the document has the hyphenated form elsewhere, or uses its parts
    as words of their own. It goes when the joined form exists, or when the first part is not a word.
    """
    lines = text.split("\n")
    vocabulary = {w.lower() for line in lines for w in re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", line.rstrip().rstrip("-"))}
    ends = Counter(m.group(1).lower() for line in lines if (m := re.search(r"([^\W\d_]+)-\s*$", line)))
    words = Counter(w.lower() for w in re.findall(r"[^\W\d_]+", text))
    out, done = [], []
    for line in lines:
        cut = re.search(r"([^\W\d_]+)-\s*$", out[-1]) if out and not out[-1].startswith("|") else None
        start = re.match(r"\s*([^\W\d_]+)", line)
        if not cut or not start or not start.group(1)[0].islower():
            out.append(line)
            continue
        a, b = cut.group(1), start.group(1)
        low_a, low_b = a.lower(), b.lower()
        first_is_word = words[low_a] > ends[low_a]
        both_words = first_is_word and (words[low_b] > 1 or (len(a) > 3 and len(b) > 4))
        keep = f"{low_a}-{low_b}" in vocabulary or low_b in SUFFIXES or (low_a + low_b not in vocabulary and both_words)
        out[-1] = out[-1].rstrip()[: None if keep else -1] + line.strip()
        done.append(f"{a}+{b} = {a}{'-' if keep else ''}{b}")
    return "\n".join(out), done


def join_split_emphasis(text):
    """'**a** **b**' -> '**a b**', after hard-wrapped lines were joined."""
    text = re.sub(r"(?<=[^\s*])(\*{1,3}) \1(?=[^\s*])", " ", text)
    # A long line without final punctuation goes on with the lowercase emphasis below it.
    return re.sub(r"^(.{40,}[^\s.!?:;…*|])[ \t]*\n(?=\*{1,3}[a-zß-ÿ])", r"\1 ", text, flags=re.M)
