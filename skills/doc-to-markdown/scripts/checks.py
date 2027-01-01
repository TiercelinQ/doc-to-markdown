"""Compare a converted Markdown file with its source, and write the reviewer's file.

Only doubtful passages are kept, so that a reviewer does not have to read both documents.
"""

import bisect
import difflib
import html
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _common import badness, strip_artifacts  # noqa: E402
from check_fidelity import _FENCE, _HR, _TABLE_SEP  # noqa: E402
from diagnose import analyse  # noqa: E402

# A word, hyphenated or not (also across a line break), a decimal number, or anything else.
WORD = re.compile(r"\d+(?:[.,]\d+)+|[^\W\d_]+(?:-(?:[ \t]*\n[ \t]*)?[^\W\d_]+)*|\w+")
LIST_MARK = re.compile(r"^\s*(?:>+\s*)?(?:[-*+•●▪◦·]\s+)?(?:\d{1,3}[.)](?:\s+|$))?")
IMAGE_NOTE = re.compile(r"\[image(?:: [^\]\n]*)?\](?!\()")  # written by prepare.py
IMAGE = re.compile(r"!\[([^\]]*)\]\((?:[^()]|\([^)]*\))*\)")
EXTRA_LABELS = {".pptx": {"Notes", "Chart", "Category"}}
SHINGLE = 3
MAX_ITEMS = 60  # beyond this the conversion is bad as a whole, more examples do not help
MAX_ROWS = 15  # examples of table rows that do not match
ORDER_LIMIT = 0.08  # share of words found, but not next to their source neighbours


def plain(text, is_markdown):
    """Drop markup but keep every line, so that positions still give line numbers."""
    text = strip_artifacts(text)[0]
    out = []
    for line in text.split("\n"):
        if is_markdown:
            if _FENCE.match(line) or _HR.match(line) or ("|" in line and _TABLE_SEP.match(line)):
                out.append("")
                continue
            line = re.sub(r"^\s{0,3}#{1,6}\s+", "", line)
            line = re.sub(r"\[\[?[^\[\]]{1,4}\]?\]\(#(?:foot|end)note[^)]*\)", " ", line)  # Word notes
            line = IMAGE_NOTE.sub(" ", IMAGE.sub(" ", line))
            line = re.sub(r"<(https?://[^>\s]+)>", r"\1", line)
            line = re.sub(r"\]\((?:[^()\s]|\([^)\s]*\))*(?:\s+\"(?:[^\"\\]|\\.)*\")?\)", "] ", line)  # link targets
            line = re.sub(r"</?[A-Za-z!][^>\n]*>", " ", line)
            line = html.unescape(line)
            line = re.sub(r"\\([^\w\s])", r"\1", line)
            line = line.replace("*", "")
        line = LIST_MARK.sub("", line)
        out.append(line.replace("_", " "))
    return unicodedata.normalize("NFKC", "\n".join(out))


class Words:
    def __init__(self, text, is_markdown):
        text = plain(text, is_markdown)
        starts = [0] + [m.end() for m in re.finditer("\n", text)]
        self.tokens, self.lines = [], []
        for match in WORD.finditer(text):
            token = re.sub(r"-\s*", "", match.group(0))
            token = re.sub(r"^(\d+)\.0{1,2}$", r"\1", token)
            self.tokens.append(token)
            self.lines.append(bisect.bisect_right(starts, match.start()))
        self.count = Counter(self.tokens)
        self.at = {}
        self.times = Counter()
        for i in range(len(self.tokens) - SHINGLE + 1):
            group = tuple(self.tokens[i: i + SHINGLE])
            self.at.setdefault(group, i)
            self.times[group] += 1

    def in_context(self, other):
        """For each token, whether one of the 3-word groups around it exists in `other`."""
        n = len(self.tokens)
        known = [False] * n
        for i in range(n - SHINGLE + 1):
            if tuple(self.tokens[i: i + SHINGLE]) in other.at:
                for k in range(i, i + SHINGLE):
                    known[k] = True
        return known

    def excerpt(self, first, last, around=6):
        before = " ".join(self.tokens[max(0, first - around): first])
        after = " ".join(self.tokens[last + 1: last + 1 + around])
        return f"{before} [[{' '.join(self.tokens[first: last + 1])}]] {after}".strip()


def passages(words, other, ignore=frozenset()):
    """Runs of words that `other` lacks, and the share of words that only changed place."""
    known = words.in_context(other)
    lacking = words.count - other.count
    flagged = [
        i for i, token in enumerate(words.tokens)
        if not known[i] and lacking[token] > 0 and token not in ignore
    ]
    runs = []
    for i in flagged:
        if runs and i - runs[-1][1] <= 2:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    moved = sum(1 for i, k in enumerate(known) if not k) - len(flagged)
    return runs, moved / max(len(words.tokens), 1)


def lost_copies(words, other):
    """Passages printed several times in `words` and fewer times, but not zero, in `other`.

    `passages` cannot see them, because one copy is still there.
    """
    lacking = words.count - other.count
    marked = set()
    for i in range(len(words.tokens) - SHINGLE + 1):
        group = tuple(words.tokens[i: i + SHINGLE])
        if words.times[group] > other.times[group] > 0 and all(lacking[t] > 0 for t in group):
            marked.update(range(i, i + SHINGLE))
    runs, seen, out = [], set(), []
    for i in sorted(marked):
        if runs and i - runs[-1][1] <= 2:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    for first, last in runs:
        text = tuple(words.tokens[first: last + 1])
        if len(text) >= 5 and text not in seen:
            seen.add(text)
            lines = [words.lines[a] for a, b in runs if tuple(words.tokens[a: b + 1]) == text]
            out.append((first, last, lines))
    return out


def group_same(items):
    """One item for the same doubtful words found in several places."""
    out, seen = [], {}
    for item in items:
        words = tuple(re.findall(r"\[\[.*?\]\]", item.get("source", "") + item.get("result", "")))
        first = seen.setdefault((item["kind"], words), item)
        if first is item or not words:
            out.append(item)
        else:
            first.setdefault("also", []).append(item.get("result_line", item.get("source_line")))
    return out


def signature(cells):
    joined = ["".join(WORD.findall(plain(c, True))) for c in cells]
    return tuple(re.sub(r"^(\d+)\.0{1,2}$", r"\1", c) for c in joined if c)


def table_rows(text):
    """[(line number, cells)] of the Markdown tables."""
    out = []
    for number, line in enumerate(text.split("\n"), 1):
        if line.lstrip().startswith("|") and not _TABLE_SEP.match(line):
            cells = re.split(r"(?<!\\)\|", line.strip())[1:]
            out.append((number, [c.replace("\\|", "|").strip() for c in (cells[:-1] if line.rstrip().endswith("|") else cells)]))
    return out


def ragged_rows(text):
    """Rows whose cell count differs from the header row of their own table."""
    bad, width, previous = [], 0, 0
    for number, cells in table_rows(text):
        if number > previous + 2 or not previous:
            width = len(cells)
        elif len(cells) != width:
            bad.append(number)
        previous = number
    return bad


def compare(state, result_path):
    """Return (summary, items, reasons). Each item is one doubtful passage."""
    work = Path(state["work"])
    result = Path(result_path).read_text(encoding="utf-8")
    items, reasons = [], []
    ext, full = state["ext"], state["mode"] == "full"
    compared = result
    if ext == ".epub":  # markitdown adds the book's metadata on top, blank the lines to keep their numbers
        head = re.match(r"(?:\*\*\w+:\*\* .*\n)+", result)
        compared = "\n" * head.group(0).count("\n") + result[head.end():] if head else result
    summary = {"result_words": 0, "missing": 0, "added": 0, "rows_missing": 0, "order": 0.0}

    if state["has_source"]:
        src = Words((work / "source.txt").read_text(encoding="utf-8"), False)
        res = Words(compared, True)
        summary["result_words"] = len(res.tokens)
        missing, moved = passages(src, res)
        added, _ = passages(res, src, EXTRA_LABELS.get(ext, frozenset()))
        used = set()
        if ext in (".html", ".htm", ".epub"):
            # HTML does not say where a menu or button ends: same letters, other spaces, is no defect.
            in_res, in_src = "".join(res.tokens), "".join(src.tokens)
            missing = [r for r in missing if len(run := "".join(src.tokens[r[0]: r[1] + 1])) < 12 or run not in in_res]
            added = [r for r in added if len(run := "".join(res.tokens[r[0]: r[1] + 1])) < 12 or run not in in_src]
        added_lines = {}
        for first, last in added:
            added_lines.setdefault(res.lines[first], []).append((first, last))
        for first, last in missing:
            anchor = next((res.at[tuple(src.tokens[i - 2: i + 1])] for i in range(first - 1, max(first - 12, 1), -1) if tuple(src.tokens[i - 2: i + 1]) in res.at), None)
            item = {"kind": "missing", "source_line": src.lines[first], "source": src.excerpt(first, last)}
            if anchor is not None:
                line = res.lines[min(anchor + 2, len(res.lines) - 1)]
                item["result_line"] = line
                near = [r for n in (line, line + 1, line + 2) for r in added_lines.get(n, []) if r not in used]
                if near:
                    used.add(near[0])
                    item["kind"] = "changed"
                    item["result_line"] = res.lines[near[0][0]]
                    item["result"] = res.excerpt(*near[0])
            items.append(item)
        for run in map(tuple, added):
            if run not in used:
                items.append({"kind": "added", "result_line": res.lines[run[0]], "result": res.excerpt(*run)})
        for first, last, lines in lost_copies(src, res):
            items.append({"kind": f"repeated text, one copy missing (source lines {lines})", "source": src.excerpt(first, last)})
        for first, last, lines in lost_copies(res, src):
            items.append({"kind": f"repeated text, one copy too many (result lines {lines})", "result_line": lines[0], "result": res.excerpt(first, last)})
        items = group_same(items)
        summary["missing"] = sum(last - first + 1 for first, last in missing)
        summary["added"] = sum(last - first + 1 for first, last in added)
        summary["order"] = round(moved, 3)
        if items:
            reasons.append(f"{len(items)} passages differ from the source")
        if moved > ORDER_LIMIT:
            reasons.append(f"{moved:.0%} of the words are not next to the same words as in the source (columns or reading order)")

        rows = json.loads((work / "rows.json").read_text(encoding="utf-8"))
        found = Counter(signature(cells) for _, cells in table_rows(result))
        for row in rows:
            key = signature(row)
            if key and found[key]:
                found[key] -= 1
            elif key:
                summary["rows_missing"] += 1
                if summary["rows_missing"] <= MAX_ROWS:
                    items.append({"kind": "table row", "source": " | ".join(row)[:200]})
        if summary["rows_missing"]:
            reasons.append(f"{summary['rows_missing']} table rows do not match the source")

    report = analyse(result_path)
    bad = badness(result)
    if bad and bad > state.get("source_badness", 0):
        reasons.append(f"garbled characters remain (score {bad})")
    ragged = ragged_rows(result)
    if ragged:
        reasons.append("table rows with a different number of cells")
    has_table = bool(report["structure"]["table_lines"]) or bool(state.get("table_pages"))
    if ext == ".pdf" and has_table:
        reasons.append("PDF tables: scripts cannot check the cells")
    if ext == ".pdf" and full:
        reasons.append("PDF headings: scripts rebuilt them from the fonts")
    if any("equations" in n for n in state["notes"]):
        reasons.append("equations: scripts cannot compare them")
    if "ENCODING_GUESSED" in state["notes"]:
        reasons.append("the encoding of the file was guessed: check that the words are real words")
    if full or not state["has_source"]:
        if report["wrapping"]["hyphenation_candidates"]:
            reasons.append("words cut by a hyphen at a line end")
        if state.get("hyphens"):
            reasons.append("words cut at a line end were joined by rule")
    summary["ragged"] = ragged
    summary["report"] = report
    return summary, items, reasons


def write_review(state, summary, items, reasons, result_path, previous=None):
    """Write the only file a reviewer has to read first. Return its path."""
    work = Path(state["work"])
    text = Path(result_path).read_text(encoding="utf-8")
    report = summary["report"]
    out = [
        f"# Review file, round {state['round']}",
        "",
        f"- mode: {state['mode']}" + ("" if state["mode"] == "full" else " (judge the text only, not the formatting)"),
        f"- source document: {state['source']}",
        f"- source text, read without markitdown: {work / 'source.txt' if state['has_source'] else 'none'}",
        f"- result to judge: {result_path}",
        f"- size: {state['size'] or 'n/a'}",
        *[f"- note: {n}" for n in state["notes"]],
        "",
        "## Why a review is needed",
        "",
        *[f"- {r}" for r in reasons],
        "",
        f"## Doubtful passages ({len(items)})",
        "",
        "Doubtful words are between [[ ]]. Punctuation is not shown.",
        "",
    ]
    for n, item in enumerate(items[:MAX_ITEMS], 1):
        out.append(f"{n}. {item['kind']}")
        if "source" in item:
            out.append(f"   - source{' line ' + str(item['source_line']) if 'source_line' in item else ''}: {item['source']}")
        if "result_line" in item:
            out.append(f"   - result line {item['result_line']}: {item.get('result', '(nothing)')}")
        if item.get("also"):
            out.append(f"   - same doubt near lines: {item['also']}")
    if len(items) > MAX_ITEMS:
        out.append(f"... and {len(items) - MAX_ITEMS} more")
    if state.get("table_pages"):
        pictures = sorted(work.glob("page-*.png"), key=lambda p: int(p.stem[5:]))
        out += ["", f"## Source pages with a table: {state['table_pages']}", "", *[f"- picture: {p}" for p in pictures]]
    tables = [n for n, _ in table_rows(text)]
    if tables and state["ext"] == ".pdf":
        spans = []
        for n in tables:
            if spans and n - spans[-1][1] <= 2:
                spans[-1][1] = n
            else:
                spans.append([n, n])
        out += ["", "## Tables in the result, by lines: " + ", ".join(f"{a}-{b}" for a, b in spans)]
    if summary["ragged"]:
        out += ["", f"## Rows with a wrong number of cells, lines: {summary['ragged'][:30]}"]
    if state["mode"] == "full":
        outline = [f"- line {n}: {line}" for n, line in enumerate(text.split("\n"), 1) if re.match(r"#{1,6} ", line)]
        out += ["", "## Headings of the result", "", *(outline[:150] or ["- none"])]
        if state.get("unplaced") and not previous:
            out += ["", "## Headings or emphasis of the PDF not found in the result", "", *[f"- {u}" for u in state["unplaced"][:40]]]
        if state.get("hyphens") and not previous:
            out += ["", "## Words joined by rule, check only these", "", ", ".join(state["hyphens"][:200])]
        wrap = report["wrapping"]
        out += [
            "",
            "## Other signs",
            "",
            f"- hyphen at line end, lines: {wrap['hyphenation_candidates']}",
            f"- doubtful line breaks, lines: {wrap['ambiguous_breaks']}",
        ]
    if previous:
        diff = [
            line for line in difflib.unified_diff(Path(previous).read_text(encoding="utf-8").split("\n"), text.split("\n"), lineterm="", n=0)
            if not line.startswith(("---", "+++"))
        ]
        out += ["", "## Changes made since the last review", "", "```diff", *diff[:200], "```"]
        if len(diff) > 200:
            out.append(f"... and {len(diff) - 200} more lines")
    path = work / f"review-{state['round']}.md"
    path.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
    return path
