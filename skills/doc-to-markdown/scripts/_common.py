"""Shared helpers for the doc-to-markdown scripts (standard library only)."""

import codecs
import re
import sys
import unicodedata
from collections import Counter

# Mojibake happens when bytes written in REAL are displayed through WRONG.
# Repair therefore does text.encode(WRONG).decode(REAL). Order is the tie-break.
WRONG_DECODERS = ["cp850", "cp437", "cp1252", "latin-1", "mac_roman", "cp1250"]
REAL_ENCODINGS = ["cp1252", "utf-8", "latin-1", "iso8859-15"]

UPPER_ACCENT = "ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏÐÑÒÓÔÕÖØÙÚÛÜÝÞ"
LOWER = "a-zß-öø-ÿ"

LIGATURES = {
    "ﬀ": "ff",
    "ﬁ": "fi",
    "ﬂ": "fl",
    "ﬃ": "ffi",
    "ﬄ": "ffl",
    "ﬅ": "st",
    "ﬆ": "st",
}
SOFT_HYPHEN = "­"

TERMINAL = ".!?…:;"


def setup_stdout():
    """Windows consoles default to a legacy code page; force UTF-8 output."""
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except AttributeError:
        pass


# ---------------------------------------------------------------- decoding


def decode_bytes(data):
    """Return (text, encoding_label). Never raises; unknown bytes become U+FFFD."""
    if data.startswith(codecs.BOM_UTF8):
        return data[3:].decode("utf-8"), "utf-8 (BOM)"
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return data.decode("utf-32"), "utf-32 (BOM)"
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16"), "utf-16 (BOM)"
    if b"\x00" in data[:4096]:
        pairs = max(len(data) // 2, 1)
        even, odd = data[0::2].count(0), data[1::2].count(0)
        if odd / pairs > 0.3 and even / pairs < 0.05:
            return data.decode("utf-16-le", errors="replace"), "utf-16-le (no BOM)"
        if even / pairs > 0.3 and odd / pairs < 0.05:
            return data.decode("utf-16-be", errors="replace"), "utf-16-be (no BOM)"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace"), "cp1252 (fallback, uncertain)"


def split_eol(text):
    """Return (text with LF endings, original EOL label)."""
    if "\r\n" in text:
        label = "CRLF"
    elif "\r" in text:
        label = "CR"
    else:
        label = "LF"
    return text.replace("\r\n", "\n").replace("\r", "\n"), label


# ---------------------------------------------------------------- mojibake

_C1 = re.compile("[\u0080-\u009f]")
_BOX = re.compile("[─-▟]")
_MID_UPPER = re.compile(f"[{LOWER}][{UPPER_ACCENT}](?=[{LOWER}]|\\W|$)")
# Lead bytes of UTF-8 sequences as shown by cp1252/latin-1 (Ã Â â€) and by mac_roman (√ ¬ ‚Ä)
_UTF8_LEFTOVER = re.compile(
    r"Ã[^\x00-\x7f]|Â[ -¿]|â€|√[^\x00-\x7f]|¬[^\x00-\x7f]|‚Ä[^\x00-\x7f]"
)
_NON_ASCII_WORD = re.compile(r"\w*[^\x00-\x7f]\w*")
_NON_ASCII_RUN = re.compile(r"[^\x00-\x7f]+")


def _script(ch):
    if ord(ch) < 128:
        return "LATIN"
    return unicodedata.name(ch, "?").split(" ", 1)[0]


def _mixed_script_words(text):
    count = 0
    for word in _NON_ASCII_WORD.findall(text):
        scripts = {_script(c) for c in word if c.isalpha()}
        if len(scripts & {"LATIN", "GREEK", "CYRILLIC"}) > 1:
            count += 1
    return count


def badness(text):
    """Weighted count of patterns that real Latin-script text almost never has.

    Mid-word capital accented letters (sensibilitÚ), box-drawing characters,
    C1 controls, UTF-8 leftovers (Ã©) and Latin/Greek/Cyrillic mixes are the
    signatures of text decoded with the wrong code page.
    """
    return (
        3 * text.count("�")
        + 2 * len(_C1.findall(text))
        + 2 * len(_BOX.findall(text))
        + 2 * len(_MID_UPPER.findall(text))
        + 2 * len(_UTF8_LEFTOVER.findall(text))
        + 2 * _mixed_script_words(text)
    )


_NATURAL = set("“”‘’‚„«»‹›–—…•°·€™‰¿¡ºª½¼¾±©®§¶µ²³¹ ŒœŸ")


def natural_share(text):
    """(natural, total) over non-ASCII characters.

    Natural means a West-European letter or a common typographic mark. A low share after
    a repair means the chosen mapping is probably wrong, or the text is not West-European
    (in which case the mapping needs a human check anyway).
    """
    chars = [c for c in text if ord(c) > 127]
    ok = sum(1 for c in chars if "À" <= c <= "ÿ" and c not in "×÷" or c in _NATURAL)
    return ok, len(chars)


def reverse_mojibake(text, wrong, real):
    """Re-decode each run of non-ASCII characters. Returns (text, mapping, unresolved).

    A run that cannot be encoded with `wrong` or decoded with `real` is left as is
    and reported, so text that was already correct is not damaged.
    """
    mapping, unresolved = Counter(), Counter()

    def fix(match):
        run = match.group(0)
        try:
            new = run.encode(wrong).decode(real)
        except (UnicodeEncodeError, UnicodeDecodeError):
            unresolved[run] += 1
            return run
        if new != run:
            mapping[(run, new)] += 1
        return new

    return _NON_ASCII_RUN.sub(fix, text), mapping, unresolved


def best_mojibake_fix(text, max_passes=2):
    """Try every (wrong, real) pair and keep one only if it clearly lowers badness.

    A pair whose REAL side is UTF-8 and where every run decodes is "strict": random
    bytes almost never form valid UTF-8, so it is strong evidence and wins over a
    pair with a lower score but weaker evidence, and it only has to lower the score (a
    double-encoded text is still bad after one pass). Other pairs must cut it to 40%.

    Returns (fixed_text, passes). Each pass is a dict with the pair, the badness
    before/after, the mapping and the unresolved runs. An empty list means the
    text shows no mojibake or no candidate was convincing.
    """
    passes, current = [], text
    for _ in range(max_passes):
        before = badness(current)
        if before < 2:
            break
        good = []
        for wrong in WRONG_DECODERS:
            for real in REAL_ENCODINGS:
                if wrong == real:
                    continue
                new, mapping, unresolved = reverse_mojibake(current, wrong, real)
                if new == current:
                    continue
                after = badness(new)
                strict = real == "utf-8" and not unresolved
                limit = before if strict else before * 0.4
                if after <= limit and before - after >= 2:
                    rank = (not strict, after, sum(unresolved.values()))
                    good.append((rank, wrong, real, new, mapping, unresolved, after))
        if not good:
            break
        _, wrong, real, new, mapping, unresolved, after = min(good, key=lambda c: c[0])
        passes.append(
            {
                "wrong": wrong,
                "real": real,
                "badness_before": before,
                "badness_after": after,
                "mapping": mapping,
                "unresolved": unresolved,
            }
        )
        current = new
    return current, passes


def strip_artifacts(text):
    """Expand ligatures and drop soft hyphens. Run AFTER mojibake repair."""
    counts = Counter()
    for lig, plain in LIGATURES.items():
        n = text.count(lig)
        if n:
            counts["ligatures expanded"] += n
            text = text.replace(lig, plain)
    n = text.count(SOFT_HYPHEN)
    if n:
        counts["soft hyphens removed"] += n
        text = text.replace(SOFT_HYPHEN, "")
    return text, counts


# ------------------------------------------------------------ line structure

_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_HEADING = re.compile(r"^\s{0,3}#{1,6}(\s|$)")
_HR = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_QUOTE = re.compile(r"^\s{0,3}>")
_HTML = re.compile(r"^\s{0,3}<[A-Za-z!/]")
LIST_RE = re.compile(r"^(\s*)([-*+•●▪◦·]|\d{1,3}[.)])(\s+|$)")
SPACES_RE = re.compile(r"[ \t]{2,}")
_CONT_START = re.compile(rf"^[{LOWER}«“‘(\[%,;.:!?)»”]")


def classify(lines):
    """One kind per line: blank, fence, code, heading, hr, table, quote, html, list, text."""
    kinds, in_fence = [], False
    for line in lines:
        if _FENCE.match(line):
            in_fence = not in_fence
            kinds.append("fence")
        elif in_fence:
            kinds.append("code")
        elif not line.strip():
            kinds.append("blank")
        elif _HEADING.match(line):
            kinds.append("heading")
        elif _HR.match(line):
            kinds.append("hr")
        elif line.lstrip().startswith("|") or line.count("|") >= 2:
            kinds.append("table")
        elif _QUOTE.match(line):
            kinds.append("quote")
        elif _HTML.match(line):
            kinds.append("html")
        elif LIST_RE.match(line):
            kinds.append("list")
        elif line.startswith(("    ", "\t")):
            kinds.append("code")
        else:
            kinds.append("text")
    return kinds


def wrap_width(lines, kinds):
    """Typical full-line width: 90th percentile of text line lengths."""
    sizes = sorted(
        len(line.strip())
        for line, kind in zip(lines, kinds)
        if kind in ("text", "list") and len(line.strip()) >= 20
    )
    if len(sizes) < 5:
        return 80
    return sizes[int(len(sizes) * 0.9)]


def can_join(prev, nxt, width):
    """True when `nxt` looks like the mid-sentence continuation of `prev`.

    Conservative on purpose: the previous line must be long (not a title), must not
    end a sentence, and the next line must start like a continuation (lowercase,
    opening quote or bracket, closing punctuation). A trailing hyphen is left alone
    because "ex-" + "emple" and "Au-" + "delà" cannot be told apart without the source.
    """
    p, n = prev.rstrip(), nxt.strip()
    if not p or not n:
        return False
    if prev.endswith("  ") or p.endswith("\\"):
        return False
    if p[-1] in TERMINAL:
        return False
    if p.endswith("-") and len(p) > 1 and p[-2].isalpha():
        return False
    if len(p) < 0.5 * width:
        return False
    return bool(_CONT_START.match(n))
