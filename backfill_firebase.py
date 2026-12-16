"""One-time upload of the CSV history in data/ to Firebase (safe to run again: it overwrites
the same documents rather than adding copies).

    FIREBASE_SERVICE_ACCOUNT='{...}' python backfill_firebase.py
"""

import sys

import enrollment as en
import store


def main() -> int:
    if store.db() is None:
        return 1
    terms = en.load_terms()
    n = 0
    for term, info in terms.items():
        store.save_term(term, info)
        hist = en.load_history(term)
        for stamp in sorted(hist["date"].unique()):
            store.save_snapshot(term, stamp, en.snapshot(hist, stamp))
            n += 1
        final = en.finals_path(term)
        if final.exists() and info.get("final_stamp"):
            snap = en.load_finals()
            store.save_final(term, info["final_stamp"], snap[snap["term"] == term], info)
    print(f"Uploaded {len(terms)} semesters and {n} snapshots to Firebase.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
