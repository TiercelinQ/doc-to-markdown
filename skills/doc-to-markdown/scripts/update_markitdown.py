#!/usr/bin/env python3
"""Check the PyPI install of markitdown, and install a version only when asked.

Usage:
  update_markitdown.py                    report only, nothing is installed
  update_markitdown.py --install 0.1.10   install that version, with a smoke test and a rollback

Prints one status line: CURRENT, AVAILABLE, MISSING, OFFLINE, UPDATED, ROLLED_BACK or FAILED,
and a WARNING line when the version kept is older than MIN_VERSION.
Exit code 1 on FAILED.
"""

import argparse
import importlib.util
import re
import subprocess
import sys
import tempfile
from pathlib import Path

PACKAGE = "markitdown[all]"
MIN_VERSION = "0.1.10"  # older releases accept older PDF and DOCX parsers
# Libraries of the [all] extra that the conversion and the comparison need.
EXTRAS = ("pdfplumber", "pdfminer", "mammoth", "pandas", "openpyxl", "xlrd", "pptx", "defusedxml")


def run(*args, cwd, timeout=600):
    # cwd is an empty temporary folder: `python -m` would otherwise import modules from it.
    command = [sys.executable, "-m", *args]
    try:
        return subprocess.run(command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(command, 1, "", f"{args[0]} did not answer within {timeout} s")


def installed(cwd):
    out = run("pip", "show", "markitdown", cwd=cwd).stdout
    match = re.search(r"^Version: (\S+)", out, re.M)
    return match.group(1) if match else None


def extras_missing():
    return any(importlib.util.find_spec(name) is None for name in EXTRAS)


def smoke_test(cwd):
    """Return an error message, or None when a small conversion works."""
    src, out = Path(cwd) / "smoke.html", Path(cwd) / "smoke.md"
    out.unlink(missing_ok=True)
    src.write_text("<html><body><h1>Smoke</h1><p>caf\u00e9</p></body></html>", encoding="utf-8")
    res = run("markitdown", str(src), "-o", str(out), cwd=cwd)
    if res.returncode or not out.exists():
        return (res.stderr.strip().splitlines() or ["no output file"])[-1]
    text = out.read_text(encoding="utf-8")
    return None if "# Smoke" in text and "caf\u00e9" in text else "unexpected output for the test page"


def pip_install(spec, cwd):
    res = run("pip", "install", "--upgrade", "--disable-pip-version-check", spec, cwd=cwd)
    return None if res.returncode == 0 else (res.stderr.strip().splitlines() or ["pip failed"])[-1]


def version_key(version):
    return [int(n) for n in re.findall(r"\d+", version)]


def warn_if_old(version):
    if version_key(version) < version_key(MIN_VERSION):
        print(f"WARNING {version} is older than {MIN_VERSION}: its document parsers may have known security defects")


def check(before, cwd):
    res = run("pip", "index", "versions", "markitdown", "--disable-pip-version-check", cwd=cwd, timeout=60)
    latest = re.match(r"markitdown \((\S+)\)", res.stdout)
    incomplete = not before or extras_missing()
    if not latest:
        if incomplete:
            print("FAILED markitdown or its format libraries are missing and PyPI is unreachable")
            sys.exit(1)
        print(f"OFFLINE version check failed, keeping {before}")
        warn_if_old(before)
        return
    latest = latest.group(1)
    if incomplete:
        print(f"MISSING {latest}")
    elif version_key(before) >= version_key(latest):
        print(f"CURRENT {before}")
    else:
        print(f"AVAILABLE {before} -> {latest}")
        warn_if_old(before)


def install(version, before, cwd):
    error = pip_install(f"{PACKAGE}=={version}", cwd) or smoke_test(cwd)
    if not error:
        print(f"UPDATED {before} -> {version}")
        return
    if not before:
        print(f"FAILED {error}")
        sys.exit(1)
    undo = pip_install(f"{PACKAGE}=={before}", cwd) or smoke_test(cwd)
    if undo:
        print(f"FAILED install of {version}: {error}; rollback to {before}: {undo}")
        sys.exit(1)
    print(f"ROLLED_BACK {version} failed ({error}), back to {before}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--install", metavar="VERSION")
    args = ap.parse_args()
    if args.install and not re.fullmatch(r"\d+(\.\d+)*([a-z]+\d+)?", args.install):
        ap.error("VERSION must look like 0.1.10")

    with tempfile.TemporaryDirectory() as tmp:
        before = installed(tmp)
        if args.install:
            install(args.install, before, tmp)
        else:
            check(before, tmp)


if __name__ == "__main__":
    main()
