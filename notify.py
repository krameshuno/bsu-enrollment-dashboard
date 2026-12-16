"""Daily email: what changed in enrollment since the last snapshot.

    python notify.py snapshot   before collecting: note each term's latest snapshot day
    python notify.py report     after collecting: compare and email every change

Email settings (repository secrets, never in the code):
    EMAIL_API_URL      the email web service's URL
    EMAIL_SOURCE       sender address the service sends from
    EMAIL_TO           recipient address(es), comma-separated
    EMAIL_SENDER_NAME  optional sender name
Without them, the message is printed and added to the run's summary page.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pandas as pd
import requests

import config
import enrollment as en

MAX_BODY = 3500        # characters; longer reports are trimmed with a link to the dashboard
BEFORE_FILE = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "enrollment_before.json"


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------
def _recipients() -> list[str]:
    return [a.strip() for a in os.environ.get("EMAIL_TO", "").split(",") if a.strip()]


def send_email(subject: str, body: str) -> str:
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as fh:
            fh.write(f"### {subject}\n\n```\n{body}\n```\n\n")
    if not (_recipients() and os.environ.get("EMAIL_API_URL") and os.environ.get("EMAIL_SOURCE")):
        print(f"Email not configured (add EMAIL_API_URL, EMAIL_SOURCE, and EMAIL_TO secrets).\n\n{subject}\n\n{body}")
        return "printed"
    sender = os.environ.get("EMAIL_SENDER_NAME") or "AFISE dashboard"
    if len(body) > MAX_BODY:                     # the service takes the message in the URL
        cut = body[:MAX_BODY].rsplit("\n", 1)[0]
        body = (cut + f"\n\n(The rest of today's changes are on the dashboard's Changes tab: "
                f"{config.APP_URL})")
    for address in _recipients():
        r = requests.get(os.environ["EMAIL_API_URL"], timeout=30, params={
            "name": sender, "email": address, "subject": subject, "body": body,
            "from": sender, "source": os.environ["EMAIL_SOURCE"]})
        if r.status_code >= 400:
            raise RuntimeError(f"Email service returned HTTP {r.status_code}: {r.text[:200]}")
        # Log only the message id: the service echoes the request (addresses included),
        # and this repository's run logs are public.
        try:
            msg_id = (r.json().get("data") or {}).get("MessageId", "none")
            err = r.json().get("err")
        except ValueError:
            msg_id, err = "unreadable reply", None
        if err:
            raise RuntimeError(f"Email service reported an error: {str(err)[:200]}")
        print(f"Email service sent the message (HTTP {r.status_code}, message id {msg_id}).")
    return "sent"


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
def take_snapshot() -> None:
    terms = en.load_terms()
    state = {t: {"available": info.get("available", False),
                 "last_snapshot": info.get("last_snapshot")} for t, info in terms.items()}
    BEFORE_FILE.write_text(json.dumps(state))
    print(f"Noted {len(state)} terms.")


def _signed(n) -> str:
    n = int(n)
    return f"+{n}" if n > 0 else str(n)


def _sec(r: dict) -> str:
    return f"{r['course']}-{r['section']} ({r['title']})"


def term_report(term: str, base_day: str | None) -> tuple[list[str], int]:
    """One term's email section: AFISE, then PHIS and PHIT separately, then the faculty view."""
    hist_all = en.load_history(term)
    if hist_all.empty:
        return [], 0
    lines, n = _group_report(en.afise(hist_all), term, base_day, f"{term.upper()} AFISE")
    extra = en.extra(hist_all)
    if len(extra):
        more, m = _group_report(extra, term, base_day,
                                "PHIS AND PHIT (separate, not included in the AFISE totals above)")
        lines += [""] + more
        n += m
    mine = en.faculty(hist_all)
    if len(mine):
        now = en.snapshot(mine, hist_all["date"].max())
        t = en.totals(now)
        lines += ["", f"{config.FACULTY_NAME.upper()}'S CLASSES: {t['enrolled']:,} students in "
                      f"{t['sections']} sections"]
        for r in now.sort_values("enrolled", ascending=False).itertuples():
            share = (r.enrolled or 0) / t["enrolled"] if t["enrolled"] else 0
            lines.append(f"  {r.course}-{r.section} {r.title}: {int(r.enrolled or 0)} of "
                         f"{int(r.capacity or 0)} ({share:.0%} of your students)")
    return lines, n


def _group_report(hist: pd.DataFrame, term: str, base_day: str | None, title: str) -> tuple[list[str], int]:
    """Lines describing one group of subjects' changes, and how many changes there were."""
    if hist.empty:
        return [], 0
    today = hist["date"].max()
    after = en.snapshot(hist, today)
    t = en.totals(after)
    fill = f", {t['fill']:.0%} of seats filled" if t["fill"] is not None else ""
    lines = [f"{title} (as of {today})",
             f"Total enrolled: {t['enrolled']:,} in {t['sections']} sections{fill}."]
    if base_day is None or base_day == today:
        base_day = en.previous_day(hist, today)
    subj = en.by_subject(after)
    if base_day is None:
        lines.append("First snapshot of this term, so there is nothing to compare yet.")
        for s, r in subj.iterrows():
            lines.append(f"  {s}: {int(r['enrolled']):,} enrolled, {int(r['sections'])} sections")
        return lines, 1
    before = en.snapshot(hist, base_day)
    tb = en.totals(before)
    lines[1] += f" Change since {base_day}: {_signed(t['enrolled'] - tb['enrolled'])}."
    sb = en.by_subject(before)["enrolled"]
    lines.append("By subject:")
    for s, r in subj.iterrows():
        d = r["enrolled"] - sb.get(s, 0)
        lines.append(f"  {s}: {int(r['enrolled']):,} enrolled ({_signed(d)})")

    ch = en.section_changes(before, after)
    up = [r for r in ch["changed"] if r["change"] > 0]
    down = [r for r in ch["changed"] if r["change"] < 0]
    limits = [r for r in ch["changed"] if r["capacity_change"]]
    status = [r for r in ch["changed"] if r["status"]]
    if up:
        lines.append(f"Enrollment went up in {len(up)} sections:")
        lines += [f"  {_sec(r)}: {int(r['before'])} -> {int(r['after'])} ({_signed(r['change'])})" for r in up]
    if down:
        lines.append(f"Enrollment went down in {len(down)} sections:")
        lines += [f"  {_sec(r)}: {int(r['before'])} -> {int(r['after'])} ({_signed(r['change'])})" for r in down]
    if limits:
        lines.append("Seat limits changed:")
        lines += [f"  {_sec(r)}: limit {int(r['capacity_before'])} -> {int(r['capacity'])}" for r in limits]
    if status:
        lines.append("Status changed:")
        lines += [f"  {_sec(r)}: {r['status'][0]} -> {r['status'][1]}" for r in status]
    if ch["added"]:
        lines.append("New sections:")
        lines += [f"  {_sec(r)}, {r.get('meetings') or 'no meeting time'}, {r.get('instructor') or 'staff'}"
                  for r in ch["added"]]
    if ch["removed"]:
        lines.append("Sections no longer listed (possibly cancelled):")
        lines += [f"  {_sec(r)}" for r in ch["removed"]]
    n = len(ch["changed"]) + len(ch["added"]) + len(ch["removed"])
    if n == 0:
        lines.append("No section changed.")
    return lines, n


def build_report(before: dict) -> tuple[str, str, int]:
    terms = en.load_terms()
    blocks, total, news = [], 0, []
    newest = en.default_term(terms)
    for term, info in terms.items():
        if term == newest and info.get("available") and not before.get(term, {}).get("available"):
            news.append(f"New semester posted: {term} classes are now in the class search, "
                        f"and the dashboard now opens on {en.default_term(terms)}.")
    collected = sorted((t for t, i in terms.items() if i.get("last_snapshot")
                        and i.get("last_snapshot") != before.get(t, {}).get("last_snapshot")),
                       key=en.term_key, reverse=True)
    for term in collected:
        lines, n = term_report(term, before.get(term, {}).get("last_snapshot"))
        total += n
        blocks.append("\n".join(lines))
    total += len(news)
    last = json.loads(config.LAST_RUN_FILE.read_text()) if config.LAST_RUN_FILE.exists() else {}
    problems = []
    if os.environ.get("COLLECT_OUTCOME") == "failure" or last.get("failed"):
        problems.append("The collector had trouble with: " + (", ".join(last.get("failed", [])) or "the class search")
                        + ". The dashboard keeps showing the last good data, and the collection runs again in "
                        "about two hours." + f" Details: {os.environ.get('RUN_URL', 'see the Actions tab')}")
    day = last.get("date", "")
    subject = (f"AFISE dashboard {day}: {total} change{'s' if total != 1 else ''}" if total
               else f"AFISE dashboard {day}: no changes")
    if problems:
        subject += " (collection problem)"
    body = "\n\n".join(news + blocks + problems +
                       [f"Dashboard: {config.APP_URL}\nNo-logo copy: {config.FIREBASE_URL}\nSubjects: {', '.join(config.SUBJECTS)}"])
    return subject, body, total


def build_final_report() -> tuple[str, str]:
    """Email for the end-of-semester collection: each semester's final numbers."""
    last = json.loads(config.LAST_RUN_FILE.read_text()) if config.LAST_RUN_FILE.exists() else {}
    terms = en.load_terms()
    finals = en.load_finals()
    blocks = []
    for term in last.get("collected", []):
        if term in last.get("failed", []) or finals.empty:
            continue
        snap = finals[finals["term"] == term]
        if snap.empty:
            continue
        t = en.totals(snap)
        lines = [f"{term.upper()} FINAL ENROLLMENT",
                 f"{t['enrolled']:,} seats taken in {t['sections']} sections "
                 f"({t['fill']:.0%} of {t['capacity']:,} seats)." if t["fill"] else ""]
        for s, r in en.by_subject(snap).iterrows():
            lines.append(f"  {s}: {int(r['enrolled']):,} enrolled, {int(r['sections'])} sections")
        season = en.parse_term(term)[0]
        earlier = sorted((x for x in finals["term"].unique()
                          if x != term and en.parse_term(x)[0] == season and en.term_key(x) < en.term_key(term)),
                         key=en.term_key)
        if earlier:
            prev = en.totals(finals[finals["term"] == earlier[-1]])
            lines.append(f"Compared with {earlier[-1]}: {_signed(t['enrolled'] - prev['enrolled'])} seats.")
        blocks.append("\n".join(lines))
    problems = []
    if os.environ.get("COLLECT_OUTCOME") == "failure" or last.get("failed"):
        problems.append("The final collection had trouble with: " + ", ".join(last.get("failed", []) or ["the class search"])
                        + ". It is recorded as a failed job and tried again tomorrow morning.")
    subject = "AFISE dashboard: final enrollment " + ", ".join(t for t in last.get("collected", []) if t not in last.get("failed", []))
    return subject, "\n\n".join(blocks + problems + [f"Dashboard: {config.APP_URL}"])


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "report"
    if cmd == "test":
        send_email("AFISE dashboard: test email",
                   "This is a test from the AFISE enrollment dashboard. If you can read this, "
                   f"daily enrollment emails will reach you.\n\nDashboard: {config.APP_URL}")
        return 0
    if cmd == "final":
        send_email(*build_final_report())
        return 0
    if cmd == "snapshot":
        take_snapshot()
        return 0
    before = json.loads(BEFORE_FILE.read_text()) if BEFORE_FILE.exists() else {}
    try:
        subject, body, total = build_report(before)
    except Exception as exc:                     # a report bug must not fail the collection
        import traceback
        traceback.print_exc()
        subject = "AFISE dashboard: data updated, change report failed"
        body = (f"The collection finished and the data is saved, but the change report hit an "
                f"error: {exc}\nDetails: {os.environ.get('RUN_URL', 'see the Actions tab')}\n\n"
                f"Dashboard: {config.APP_URL}")
    send_email(subject, body)                    # every day, changes or not
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
