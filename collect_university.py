"""Collect registrations for every subject at Bowie State, to show AFISE's share.

The class search only gives a section's Enrolled/Limit on its detail page, so reading the
whole university takes a few hours. The work is split into shards (every n-th subject)
that GitHub Actions runs side by side every hour; combine merges them.

    python collect_university.py --shard 0 --shards 6     writes university_shard_0.csv
    python collect_university.py --combine shard_dir      adds today's totals to data/university/

data/university/sections/<year>-<season>.csv holds the latest copy of every section with its
meeting times (for the University schedule tab).

data/university/<year>-<season>.csv has one row per subject per day: date, term, subject,
sections, enrolled, capacity, credit_hours (seats x course units). It is kept apart from the AFISE files; the dashboard only
compares the two.
"""

from __future__ import annotations

import glob
import os
import sys
from pathlib import Path

import itertools

import pandas as pd

import config
from datetime import datetime
from zoneinfo import ZoneInfo
import enrollment as en
import store

TODAY = datetime.now(ZoneInfo("America/New_York")).date()

OUT_DIR = config.DATA_DIR / "university"


def subjects_listed(page) -> list[str]:
    page.wait_for_selector("#BW_CLSRCH_WRK2_SUBJECT", state="attached", timeout=30_000)
    return page.evaluate("""() => [...document.getElementById('BW_CLSRCH_WRK2_SUBJECT').options]
        .map(o => o.value.trim()).filter(v => v)""")


def shard_subjects(subjects: list[str], term: str, shard: int, shards: int) -> list[str]:
    """This shard's share of the subjects. Big subjects take longest (every section is opened), so
    subjects are dealt out largest first, by last collection's section count, back and forth across
    the shards, which keeps every shard's work about even."""
    prev = OUT_DIR / "sections" / f"{en.term_slug(term)}.csv"
    size = {}
    if prev.exists():
        try:
            size = pd.read_csv(prev).groupby("subject").size().to_dict()
        except Exception:
            size = {}
    order = sorted(subjects, key=lambda s: (-size.get(s, 10), s))
    mine = []
    for i, s in enumerate(order):
        lap, pos = divmod(i, shards)
        if (pos if lap % 2 == 0 else shards - 1 - pos) == shard:
            mine.append(s)
    return mine


def collect_shard(shard: int, shards: int, out: Path) -> int:
    from playwright.sync_api import sync_playwright   # only the shard jobs install a browser
    import collect as c
    terms = en.load_terms()
    rows = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not os.environ.get("HEADFUL"))
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"))
        page.set_default_timeout(30_000)
        page.goto(config.SEARCH_URL, wait_until="domcontentloaded", timeout=90_000)
        c.settle(page, 1500)
        c.dismiss_message(page)
        listed = [name for name, _ in c.list_terms(page)]
        # A finished semester whose section-by-section file is missing (instructors, titles) gets read once more,
        # so Combine programs and the subject pop-ups can list who taught it.
        missing = lambda t: not (OUT_DIR / "sections" / f"{en.term_slug(t)}.csv").exists()
        targets = [t for t in listed if en.tracked(t) and (en.should_collect(t, terms, c.TODAY) or missing(t))]
        print("Collecting", ", ".join(targets) or "nothing")
        for term in sorted(targets, key=en.term_key):
            if not c.choose_term(page, term):
                continue
            subjects = subjects_listed(page)
            mine = shard_subjects(subjects, term, shard, shards)
            print(f"{term}: {len(subjects)} subjects, this shard reads {len(mine)}")
            for subject in mine:
                try:
                    pages = c.result_pages(page, subject)
                    first = next(pages, [])
                except Exception as exc:
                    print(f"  {subject}: skipped ({exc})")
                    page.goto(config.SEARCH_URL, wait_until="domcontentloaded", timeout=90_000)
                    c.settle(page, 1500)
                    c.choose_term(page, term)
                    continue
                seen = set()
                for i, text in ((i, t) for texts in itertools.chain([first], pages) for i, t in enumerate(texts)):
                    row = en.parse_result_row(text)
                    if not row or row["subject"] != subject or row["class_nbr"] in seen:
                        continue
                    seen.add(row["class_nbr"])
                    info = {}
                    for _ in range(2):
                        try:
                            info = c.read_enrollment(page, i, row["class_nbr"])
                            if info.get("enrolled") is not None:
                                break
                        except Exception:
                            c.dismiss_message(page)
                    rows.append({"term": term, "subject": subject, "class_nbr": row["class_nbr"],
                                 "catalog": row.get("catalog"), "title": row.get("title"),
                                 "section": row.get("section"),
                                 "component": row.get("component"), "meetings": row.get("meetings"),
                                 "units": row.get("units"), "instructor": row.get("instructor"),
                                 "enrolled": info.get("enrolled"), "capacity": info.get("capacity")})
                print(f"  {subject}: {len(seen)} sections")
        browser.close()
    pd.DataFrame(rows, columns=["term", "subject", "class_nbr", "catalog", "title", "section", "component", "meetings",
                                "units", "instructor", "enrolled", "capacity"]).to_csv(out, index=False)
    return 0


def combine(shard_dir: str) -> int:
    files = glob.glob(os.path.join(shard_dir, "**", "university_shard_*.csv"), recursive=True)
    frames = [pd.read_csv(f, dtype={"class_nbr": str}) for f in files]
    frames = [f for f in frames if len(f)]
    if not frames:
        print("No shard data.")
        return 1
    df = pd.concat(frames).drop_duplicates(["term", "class_nbr"])
    # A shard can fail (for example, its browser download breaks) or read a subject only in part.
    # Rather than let a subject's numbers drop for that reason, keep the last copy of any subject
    # that is missing today or came back with far fewer sections, and say so in the log.
    kept = []
    for term in df["term"].unique():
        path = OUT_DIR / "sections" / f"{en.term_slug(term)}.csv"
        if not path.exists():
            continue
        try:
            old = pd.read_csv(path, dtype={"class_nbr": str})
        except Exception:
            continue
        new_n = df[df["term"] == term].groupby("subject")["class_nbr"].nunique()
        old_n = old.groupby("subject")["class_nbr"].nunique()
        short = [s for s, n in old_n.items() if n >= 5 and new_n.get(s, 0) < 0.6 * n]
        if short:
            print(f"{term}: kept the last copy of {', '.join(short)} (today's read came back short or missing)")
            df = df[~((df["term"] == term) & df["subject"].isin(short))]
            kept.append(old[old["subject"].isin(short)].drop(columns=["date"], errors="ignore"))
    if kept:
        df = pd.concat([df] + kept, ignore_index=True)
    units = pd.to_numeric(df.get("units"), errors="coerce").fillna(3.0) if "units" in df else 3.0
    df["credit_hours"] = pd.to_numeric(df["enrolled"], errors="coerce").fillna(0) * units
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # The latest copy of every section with its meeting times, for the University schedule tab
    # (overwritten each run; the daily totals below keep the history).
    if "meetings" in df:
        (OUT_DIR / "sections").mkdir(exist_ok=True)
        for term, g in df.groupby("term"):
            keep = [c for c in ["term", "subject", "catalog", "title", "class_nbr", "section", "component", "meetings",
                                "units", "instructor", "enrolled", "capacity"] if c in g]
            path = OUT_DIR / "sections" / f"{en.term_slug(term)}.csv"
            # Keep the last earlier day's copy beside it, so the Changes tab can compare sections
            # (a second run on the same day replaces today's copy and leaves the earlier day alone).
            if path.exists():
                try:
                    old = pd.read_csv(path, dtype={"class_nbr": str})
                    old_day = str(old["date"].iloc[0]) if "date" in old and len(old) else "earlier"
                    if old_day != TODAY.isoformat():
                        old.to_csv(OUT_DIR / "sections" / f"{en.term_slug(term)}-prev.csv", index=False)
                except Exception as exc:
                    print(f"{term}: could not keep the previous sections: {exc}")
            g[keep].sort_values(["subject", "catalog", "section"]).assign(date=TODAY.isoformat()).to_csv(path, index=False)
    terms = en.load_terms()
    for term, g in df.groupby("term"):
        if not en.should_collect(term, terms, TODAY):
            print(f"{term}: finished semester, read once more for its section details only; daily totals unchanged.")
            continue
        day = (g.groupby("subject").agg(sections=("class_nbr", "nunique"), enrolled=("enrolled", "sum"),
                                        capacity=("capacity", "sum"),
                                        credit_hours=("credit_hours", "sum")).reset_index())
        day.insert(0, "term", term)
        day.insert(0, "date", TODAY.isoformat())
        path = OUT_DIR / f"{en.term_slug(term)}.csv"
        old = pd.read_csv(path) if path.exists() else pd.DataFrame()
        prev_today = old[old["date"] == TODAY.isoformat()] if len(old) else old
        if len(old):
            old = old[old["date"] != TODAY.isoformat()]
        pd.concat([old, day]).to_csv(path, index=False)
        cols = [c for c in ["subject", "sections", "enrolled", "capacity", "credit_hours"] if c in day and c in prev_today]
        same = (len(prev_today) and prev_today[cols].astype(str).reset_index(drop=True)
                .equals(day[cols].astype(str).reset_index(drop=True)))
        if same:
            print(f"{term}: same totals as the last run today; Firebase not updated.")
        else:
            try:
                store.save_university(term, TODAY.isoformat(), day)
            except Exception as exc:
                print(f"{term}: could not save to Firebase: {exc}")
        print(f"{term}: {int(day['enrolled'].sum()):,} registrations in {int(day['sections'].sum())} "
              f"sections across {len(day)} subjects")
    return 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "--combine":
        sys.exit(combine(a[1] if len(a) > 1 else "."))
    shard = int(a[a.index("--shard") + 1]) if "--shard" in a else 0
    shards = int(a[a.index("--shards") + 1]) if "--shards" in a else 1
    sys.exit(collect_shard(shard, shards, Path(f"university_shard_{shard}.csv")))
