# Error catalog for converted Markdown

Families of damage seen when a document (PDF, Word, PowerPoint, HTML) is converted to
Markdown or text. Each entry gives the symptom, how to detect it, how to fix it, and the
risk. "Seen" means observed on a real file (a French PDF converted with markitdown);
"expected" means common elsewhere but not yet observed, so handle it conservatively and
check the source.

Scripts: `diagnose.py` detects, `repair_text.py` fixes what is mechanical. Entries marked
(by hand) need judgment and the source layout.

## 1. File encoding (seen)

- Symptom: a space or odd symbol between every letter, `ÿþ` or `þÿ` at the start, accents shown as `�`.
- Cause: UTF-16 (often from `>` redirection in Windows PowerShell 5.1), CRLF endings, sometimes no BOM left.
- Detect: `diagnose.py` reports the encoding. NUL bytes in the first 4 KB mean UTF-16.
- Fix: `repair_text.py` decodes and rewrites UTF-8 without BOM, LF.
- Risk: a UTF-16 file saved without BOM is guessed from NUL positions. If the guess is odd, say so.
- Tip: CLI tools with an `-o` option write UTF-8 directly.

## 2. Mojibake: wrong code page (seen)

- Symptom: accented letters replaced by other letters or symbols, consistently.
- Cause: bytes of encoding REAL displayed through code page WRONG. Reversible when the mapping is one to one.
- Detect: capital accented letters inside lowercase words (`sensibilitÚ`), box-drawing characters, `Ã©`, `â€™`, C1 control characters. `diagnose.py` tests every (WRONG, REAL) pair and shows the mapping it would apply.
- Fix: `repair_text.py` re-decodes each run of non-ASCII characters, only when the badness score drops sharply. Runs that do not map are left as they are and listed.
- Common pairs:

| Pair (REAL shown as WRONG) | Looks like | Restored |
| --- | --- | --- |
| cp1252 shown as cp850 | `Ú Ó Æ Þ Û þ ½ ╗` | `é à ’ è ê ç « »` |
| cp1252 shown as cp437 | `Θ α ╗` | `é à »` |
| UTF-8 shown as cp1252 or latin-1 | `Ã© Ã  â€™ Â«` | `é à ’ «` |
| UTF-8 shown as mac_roman | `√© √†` | `é à` |
| cp1252 shown as latin-1 | `\x92 \x85` (C1 controls) | `’ …` |

- Risk: a mapping can look right on most letters and be wrong on rare ones (`…` read as `à`). Check the mapping table against the source on the rarest characters, not the common ones.
- Limit: the plausibility score is tuned for Latin-script languages. For Greek, Cyrillic or CJK text, show the candidate mapping to the user instead of applying it blindly.
- Double mojibake (UTF-8 shown as cp1252, twice) is handled in up to two passes.

## 3. Irrecoverable characters (expected)

- Symptom: `�` (U+FFFD) or a `?` where an accent should be.
- Cause: the converter replaced bytes it could not decode. The information is gone from this file.
- Detect: `diagnose.py` lists U+FFFD with context.
- Fix (by hand): read the word from the source document. Without the source, guess only when the word is unambiguous and tell the user which words were guessed. Never replace silently.

## 4. Typographic artifacts (expected)

- Symptom: `ﬁ`, `ﬂ` ligatures that break search, invisible soft hyphens inside words.
- Fix: `repair_text.py` expands ligatures to letters and removes U+00AD, after the mojibake step (some mojibake contains U+00AD legitimately, for example `í` as `Ã­`).
- Not touched: non-breaking spaces and French spacing around `: ; ? !` and `« »`. Convert them only on request.

## 5. Lost headings and emphasis (seen) (by hand)

- Symptom: title, section titles, bold, italic and underlined words became plain lines.
- Fix: view the source page (PDF pages through the Read tool, or a rendering) and apply: one `#` for the document title, `##` for section titles, `###` below that. Bold for underlined or bold labels, italic for italic notes. Underline has no Markdown form: use bold or leave plain, never HTML.
- Risk: inventing hierarchy. Use the source's visual hierarchy, not the order of lines.

## 6. Broken lists (seen)

- Symptom: a lone `-` on its own line, or `-` followed by many spaces, with the text on a later line; indentation lost.
- Fix: `repair_text.py` merges lone markers with their text and maps `•●▪◦·` to `-`. Then by hand: indent the item's description lines by two spaces so they stay inside the item.
- Lines that were separate in the source (short sentences stacked under an item) stay separate: end the line with two spaces, or split into indented paragraphs. Do not merge them into one sentence.
- Numbered lists keep their numbers as in the source.

## 7. Hard line breaks inside paragraphs (seen)

- Symptom: sentences cut at the width of the source page, one line per printed line.
- Fix: `repair_text.py` joins a line to the next only when the line is long, does not end a sentence, and the next line starts in lowercase or with an opening quote or bracket. Unclear breaks are listed by `diagnose.py` as "ambiguous"; decide them by hand from the source.
- Not joined on purpose: headings, table rows, code, quotes, list starts, and short lines (titles, addresses, verses).

## 8. Hyphenation at line end (expected)

- Symptom: `infor-` at the end of a line and `mation` at the start of the next.
- Fix (by hand): `diagnose.py` lists candidates and `repair_text.py` leaves them. Remove the hyphen only if the word is not a real compound (`Au-delà`, `peut-être`, `week-end` keep it). When unsure, check the source.

## 9. Justified text spacing (seen)

- Symptom: runs of several spaces between words.
- Fix: `repair_text.py` collapses inner runs of spaces to one, keeping indentation, code blocks, inline code and table rows as they are.

## 10. Blank lines (seen)

- Symptom: stacked blank lines, blank lines at the end of the file, inconsistent spacing around titles and items.
- Fix: `repair_text.py` keeps a single blank line between blocks and one final newline. Blank lines inside code blocks are kept.

## 11. Running headers, footers, page numbers (expected) (by hand)

- Symptom: the same short line every N lines, or a lone number, in the middle of paragraphs.
- Detect: `diagnose.py` lists repeated short lines and number-only lines.
- Fix: remove them only when they clearly are page furniture and when the source confirms it. A paragraph that was split by a page break must then be rejoined.

## 12. Tables and columns (expected) (by hand)

- Symptom: table cells on separate lines, or two text columns interleaved line by line.
- Fix: rebuild a Markdown table from the source layout, or reorder the columns. Check every cell against the source.
- Risk: high. When the layout is not clear from the source, keep the text as extracted and tell the user.

## 13. Not conversion errors

- Typos, odd capitalization or wrong foreign words that exist in the source (for example `Emotionnal` for `Emotional`). Keep them and mention them in the report.
- Source choices such as regular spaces before `?`. Keep them.
