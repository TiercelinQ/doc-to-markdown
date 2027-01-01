"""Check the manifests, then run one real conversion through the scripts."""

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "doc-to-markdown" / "scripts"


def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def run(script, *args):
    res = subprocess.run([sys.executable, str(SCRIPTS / script), *args], capture_output=True, text=True, encoding="utf-8")
    print(res.stdout, res.stderr, sep="")
    assert res.returncode == 0, f"{script} exited with {res.returncode}"
    return res.stdout


claude, cursor = load(".claude-plugin/plugin.json"), load(".cursor-plugin/plugin.json")
assert (claude["name"], claude["version"]) == (cursor["name"], cursor["version"]), "the two manifests differ"
for folder in (".claude-plugin", ".cursor-plugin"):
    entry = load(f"{folder}/marketplace.json")["plugins"][0]
    assert entry["name"] == claude["name"], f"{folder}: wrong plugin name"

with tempfile.TemporaryDirectory() as tmp:
    source = Path(tmp) / "Sample Page.html"
    source.write_text("<html><body><h1>Budget</h1><p>The caf\u00e9 costs 1200 euros.</p>"
                      "<table><tr><th>Item</th><th>Cost</th></tr><tr><td>Chairs</td><td>300</td></tr></table>"
                      '<p><img src="https://example.com/a.png" alt="Logo"></p>'
                      "</body></html>", encoding="utf-8")
    out = run("prepare.py", str(source), "--target-dir", tmp, "--model", "full")
    work = re.search(r"^work: (.+)$", out, re.M).group(1).strip()
    run("finalize.py", work)
    text = (Path(tmp) / "sample-page.md").read_text(encoding="utf-8")
    for expected in ("# Budget", "caf\u00e9 costs 1200 euros", "| Chairs | 300 |"):
        assert expected in text, f"missing in the result: {expected}"
    assert "\\![Logo](https://example.com/a.png)" in text, "a remote image is still active"

    import openpyxl
    book = openpyxl.Workbook()
    book.active["XFD1048576"] = "x"
    huge = Path(tmp) / "huge.xlsx"
    book.save(huge)
    res = subprocess.run([sys.executable, str(SCRIPTS / "prepare.py"), str(huge), "--target-dir", tmp, "--model", "full"],
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 3 and "the limit is" in res.stdout, "an oversized sheet is not refused"

sys.path.insert(0, str(SCRIPTS))
from pdf_layout import Line, find_furniture  # noqa: E402

headers = ["Equipment", "Overview", "Overview", "Push", "Push", "Pull"]
pages = [[Line(n, top, top / 800, size, 0, text, [text], [])
          for top, size, text in ((16, 18, header), (200, 24, f"Title {n}"), (300, 14, "Overview of the plan, Push and Pull"), (400, 14, "Body"), (760, 10, str(n)))]
         for n, header in enumerate(headers, 1)]
removed = [ln.text for ln in find_furniture(pages)]
assert "Equipment" not in removed, "a header said nowhere else is lost"
assert removed.count("Overview") == 2 and "6" in removed, "running headers or page numbers are kept"
print("OK")
