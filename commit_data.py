"""Commit and push data/ even when another run pushed data in the meantime.

Two collections can finish close together (the daily run and the final or retry run), and
both change data/. Instead of a git rebase that stops on conflicts, this takes the latest
data from GitHub and merges this run's files into it:
    history and finals CSVs   rows from both, this run's row winning for the same section and time
    terms.json                per semester, the version checked most recently wins
    last_run.json, finals/    this run's

    python commit_data.py "Enrollment snapshot 2026-12-16"
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

DATA = Path("data")


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], check=check, text=True, capture_output=True)


def _newer(a: dict, b: dict) -> tuple[dict, dict]:
    key = lambda d: (d.get("last_snapshot") or "", d.get("last_checked") or "", d.get("final_stamp") or "")
    return (a, b) if key(a) >= key(b) else (b, a)


def merge_terms(theirs: dict, ours: dict) -> dict:
    out = dict(theirs)
    for term, mine in ours.items():
        if term not in out:
            out[term] = mine
            continue
        newer, older = _newer(mine, out[term])
        out[term] = {**older, **newer}
    return out


def merge_csv(theirs: Path, ours: Path) -> pd.DataFrame:
    a = pd.read_csv(theirs, dtype=str)
    b = pd.read_csv(ours, dtype=str)
    both = pd.concat([a, b], ignore_index=True)
    both = both.drop_duplicates(subset=["date", "class_nbr"], keep="last")
    return both.sort_values(["date", "subject", "catalog", "section"], kind="stable")


def merge_into(saved: Path) -> None:
    """Merge the saved copy of this run's data/ into the freshly pulled data/."""
    for src in saved.rglob("*"):
        if src.is_dir():
            continue
        rel = src.relative_to(saved)
        dst = DATA / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists() or rel.name == "last_run.json" or rel.parts[0] in ("finals", "university"):
            # A semester's final file is replaced whole by a newer final collection.
            shutil.copy2(src, dst)
        elif rel.name == "terms.json":
            merged = merge_terms(json.loads(dst.read_text()), json.loads(src.read_text()))
            dst.write_text(json.dumps(merged, indent=2) + "\n")
        elif rel.suffix == ".csv":
            merge_csv(dst, src).to_csv(dst, index=False)
        else:
            shutil.copy2(src, dst)


def rebuild_site() -> None:
    """Re-create the fast dashboard page (docs/index.html) from the merged data.

    It runs as a fresh program each time: after the reset to the newest commit, the page must be
    built with the newest build_site.py, not the copy this run loaded when it started (a change to the
    page pushed during a long run would otherwise be undone by that run's publish)."""
    import sys
    r = subprocess.run([sys.executable, "build_site.py"], text=True, capture_output=True)
    if r.returncode:                              # the data still gets saved
        print(f"Could not rebuild the fast page: {(r.stderr or r.stdout).strip()[-500:]}")


def main(message: str) -> int:
    rebuild_site()
    git("add", "data", "docs")
    if git("diff", "--cached", "--quiet", check=False).returncode == 0:
        print("No new data.")
        return 0
    saved = Path(tempfile.mkdtemp()) / "data"
    shutil.copytree(DATA, saved)
    for attempt in range(5):
        git("fetch", "--quiet", "origin", "main")
        git("reset", "--quiet", "--hard", "origin/main")
        merge_into(saved)
        rebuild_site()
        git("add", "data", "docs")
        if git("diff", "--cached", "--quiet", check=False).returncode == 0:
            print("Nothing new after merging with the latest data.")
            return 0
        git("commit", "--quiet", "-m", message)
        if git("push", "--quiet", "origin", "HEAD:main", check=False).returncode == 0:
            print(f"Pushed data{' after merging with another run' if attempt else ''}.")
            if out := __import__("os").environ.get("GITHUB_OUTPUT"):
                Path(out).open("a").write("changed=true\n")
            return 0
        print("Another run pushed first; merging again.")
    print("Could not push the data after 5 tries.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "Enrollment data"))
