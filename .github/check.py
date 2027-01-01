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
                      "</body></html>", encoding="utf-8")
    out = run("prepare.py", str(source), "--target-dir", tmp, "--model", "full")
    work = re.search(r"^work: (.+)$", out, re.M).group(1).strip()
    run("finalize.py", work)
    text = (Path(tmp) / "sample-page.md").read_text(encoding="utf-8")
    for expected in ("# Budget", "caf\u00e9 costs 1200 euros", "| Chairs | 300 |"):
        assert expected in text, f"missing in the result: {expected}"
print("OK")
