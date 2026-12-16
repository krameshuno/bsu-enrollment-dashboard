"""Quick checks that decide whether a workflow needs the browser at all (no scraping here).

    python check_jobs.py retry   is there a failed collection to retry?
    python check_jobs.py final   has a semester ended without its final collection?

Prints run=true or run=false for GitHub Actions ($GITHUB_OUTPUT) and explains why.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import config
import enrollment as en
import store


def decide(kind: str) -> tuple[bool, str]:
    terms = en.load_terms()
    if kind == "retry":
        pending = sorted({f["term"] for f in store.pending_failures()})
        last = json.loads(config.LAST_RUN_FILE.read_text()) if config.LAST_RUN_FILE.exists() else {}
        failed = sorted(set(pending) | set(last.get("failed", [])))
        if failed:
            return True, "Failed collections to retry: " + ", ".join(failed)
        return False, "No failed collections; nothing to retry."
    today = datetime.now(ZoneInfo("America/New_York")).date()
    due = [t for t in terms if en.needs_final(t, terms, today) and not store.has_final(t)]
    if due:
        return True, "Semesters ended without a final collection: " + ", ".join(due)
    return False, "No semester needs its final collection today."


def main(argv: list[str]) -> int:
    run, why = decide(argv[1] if len(argv) > 1 else "retry")
    print(why)
    for var in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"):
        if os.environ.get(var):
            with open(os.environ[var], "a") as fh:
                fh.write(f"run={'true' if run else 'false'}\n" if var == "GITHUB_OUTPUT" else why + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
