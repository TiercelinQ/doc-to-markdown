#!/usr/bin/env python3
"""After a correction round, compare result.md with the source again and write the next review file.

Usage: recheck.py WORK_DIR
The last line, NEXT, says what to do: review again, or stop after 3 rounds.
"""

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _common import setup_stdout  # noqa: E402
from checks import compare, write_review  # noqa: E402

MAX_ROUNDS = 3  # reviews of the corrected file


def main():
    setup_stdout()
    if len(sys.argv) != 2 or not (Path(sys.argv[1]) / "state.json").is_file():
        sys.exit("Usage: recheck.py WORK_DIR (the folder printed by prepare.py)")
    work = Path(sys.argv[1]).resolve()
    state = json.loads((work / "state.json").read_text(encoding="utf-8"))
    result, start = work / "result.md", work / "start.md"
    if result.read_bytes() == start.read_bytes():
        print("NEXT stop, result.md did not change since the last review")
        return
    if state["round"] > MAX_ROUNDS:
        print(f"NEXT stop, {MAX_ROUNDS} correction rounds done")
        return
    state["round"] += 1
    summary, items, reasons = compare(state, result)
    review = write_review(state, summary, items, reasons or ["check the corrections"], result, previous=start)
    shutil.copyfile(result, start)
    (work / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"correction round {state['round'] - 1} of {MAX_ROUNDS}, {len(items)} doubtful passages left")
    print(f"NEXT review {review}")


if __name__ == "__main__":
    main()
