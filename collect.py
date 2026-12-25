"""Collect sections and enrollment from Bowie State's public class search.

The class search is a PeopleSoft page that keeps its state on the server, so a headless
browser (Playwright) walks it the way a person would: pick a term, pick a subject,
search, then open each class and read Enrolled/Limit on its Availability tab.

    python collect.py                 every tracked term that is still running or upcoming
    python collect.py "Spring 2027"   one term only
    HEADFUL=1 python collect.py       watch the browser

Writes data/terms/<year>-<season>.csv (one row per section per day) and data/terms.json.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

from playwright.sync_api import Page, sync_playwright

import config
import enrollment as en
import store

NOW = datetime.now(ZoneInfo("America/New_York"))
TODAY = NOW.date()
STAMP = NOW.strftime("%Y-%m-%d %H:%M")      # one snapshot per run: morning and night
NO_CLASSES = re.compile(r"no classes available for selected term", re.I)


# ---------------------------------------------------------------------------
# Page helpers
# ---------------------------------------------------------------------------
def settle(page: Page, extra_ms: int = 400) -> None:
    """Wait for PeopleSoft's request to finish (it posts in the background)."""
    try:
        page.wait_for_load_state("networkidle", timeout=30_000)
    except Exception:
        pass
    page.wait_for_timeout(extra_ms)


def snap(page: Page, name: str) -> None:
    config.DEBUG_DIR.mkdir(exist_ok=True)
    try:
        page.screenshot(path=str(config.DEBUG_DIR / f"{name}.png"), full_page=True)
        (config.DEBUG_DIR / f"{name}.txt").write_text(page.inner_text("body"))
    except Exception as exc:                     # a screenshot must never stop the run
        print(f"  (could not save {name}: {exc})")


def submit(ctx, action: str) -> None:
    """Press a PeopleSoft control by its action name, in the page or a modal frame."""
    ctx.evaluate("a => submitAction_win0(document.win0, a)", action)


def dismiss_message(page: Page) -> bool:
    """Close a PeopleSoft message box (for example "no classes for this term")."""
    ok = page.locator("a[id='#ICOK']")
    if ok.count() and ok.first.is_visible():
        ok.first.click()
        settle(page)
        return True
    return False


def modal_frame(page: Page, must_have: str, timeout_s: int = 25):
    """The frame of an open modal whose text contains must_have."""
    end = time.time() + timeout_s
    while time.time() < end:
        for f in page.frames:
            if f == page.main_frame:
                continue
            try:
                if must_have in f.inner_text("body"):
                    return f
            except Exception:
                pass
        page.wait_for_timeout(300)
    return None


def term_frame(page: Page):
    """The term list: in the Change Term modal, or on the page itself on a first visit."""
    for f in page.frames:                        # already open
        try:
            if f.locator("a[id^='SSR_CSTRM']").count():
                return f
        except Exception:
            pass
    if page.locator("#DERIVED_SSR_FL_SSR_CHANGE_BTN").count():
        submit(page, "DERIVED_SSR_FL_SSR_CHANGE_BTN")
        settle(page)
    end = time.time() + 25
    while time.time() < end:
        for f in page.frames:
            try:
                if f.locator("a[id^='SSR_CSTRM']").count():
                    return f
            except Exception:
                pass
        page.wait_for_timeout(300)
    return None


def list_terms(page: Page) -> list[tuple[str, str]]:
    """(term name, control id) for every term in the picker."""
    f = term_frame(page)
    if f is None:
        snap(page, "no-term-list")
        raise RuntimeError("Could not find the term list on the class search page.")
    return f.evaluate("""() => [...document.querySelectorAll("a[id^='SSR_CSTRM']")]
        .map(a => [a.textContent.trim(), a.id]).filter(t => /\\d{4}$/.test(t[0]))""")


def choose_term(page: Page, term: str) -> bool:
    """Switch the search to a term. False when the term has no classes posted yet."""
    f = term_frame(page)
    ids = dict(f.evaluate("""() => [...document.querySelectorAll("a[id^='SSR_CSTRM']")]
        .map(a => [a.textContent.trim(), a.id])"""))
    if term not in ids:
        raise RuntimeError(f"{term} is not in the term list.")
    submit(f, ids[term])
    settle(page, 1200)
    if NO_CLASSES.search(page.inner_text("body")):
        dismiss_message(page)
        return False
    return True


def _results_for(page: Page, subject: str) -> str:
    """'ok' once the results list shows this subject, 'none' for no classes, '' while loading."""
    return page.evaluate("""s => {
        let t = document.body.innerText;
        for (const f of document.querySelectorAll('iframe')) {   // messages can open in a modal
            try { t += ' ' + f.contentDocument.body.innerText; } catch (e) {}
        }
        if (/No classes found|no classes available|no results|\\b0 results|not offered/i.test(t)) return 'none';
        const row = document.querySelector("tr[id^='DESCR100$0_row_']");
        return row && row.innerText.trim().startsWith(s + ' ') ? 'ok' : '';
    }""", subject)


def search_subject(page: Page, subject: str) -> list[str]:
    """Search one subject in the chosen term; returns each result row's text."""
    state = ""
    for attempt in range(3):
        try:                                     # after a term change the form reloads
            page.wait_for_selector("#BW_CLSRCH_WRK2_SUBJECT", state="attached", timeout=30_000)
        except Exception:
            dismiss_message(page)
            continue
        page.evaluate("""s => {
            const sel = document.getElementById('BW_CLSRCH_WRK2_SUBJECT');
            if (![...sel.options].some(o => o.value === s)) sel.add(new Option(s, s));
            sel.value = s; addchg_win0(sel);
            submitAction_win0(document.win0, 'BW_CLSRCH_WRK_SSR_PB_SEARCH');
        }""", subject)
        settle(page, 800)
        for _ in range(60):                      # the old subject's rows linger briefly
            state = _results_for(page, subject)
            if state:
                break
            page.wait_for_timeout(500)
        if state:
            break
        dismiss_message(page)
    if state != "ok":
        dismiss_message(page)
        if state == "":
            snap(page, f"search-{subject}")
            raise RuntimeError(f"The {subject} search did not show {subject} classes.")
        return []
    body = page.inner_text("body")
    expected = en.parse_count(body)
    rows = page.locator("tr[id^='DESCR100$0_row_']")
    for _ in range(40):                          # long lists load more as you scroll or "See More"
        if rows.count() >= expected:
            break
        try:
            rows.last.scroll_into_view_if_needed(timeout=5_000)
            page.mouse.move(640, 500)
            page.mouse.wheel(0, 4000)
        except Exception:
            pass
        # The search shows 50 results at a time. Its "See more" link loads the next 50, and it is often
        # hidden from view, so call the link's own action directly rather than clicking it.
        more = page.locator("a[id^='PTS_SEEMORE']")
        if more.count():
            before = rows.count()
            try:
                if more.first.is_visible():
                    more.first.click()
                else:
                    page.evaluate("id => submitAction_win0(document.win0, id)", more.first.get_attribute("id"))
            except Exception:
                pass
            settle(page, 1000)
            for _ in range(40):                  # wait for the next batch of rows to arrive
                if rows.count() > before:
                    break
                page.wait_for_timeout(500)
        else:
            settle(page, 1000)
    if rows.count() < expected:
        print(f"  {subject}: page says {expected} results but shows {rows.count()}")
        snap(page, f"short-{subject}")
        info = page.evaluate("""() => ({
            ids: [...document.querySelectorAll("tr[id*='_row_']")].map(r => r.id).slice(-6),
            more: [...document.querySelectorAll("a[id^='PTS_SEEMORE']")].map(a => a.id + ':' + (a.offsetParent !== null)),
            pager: [...document.querySelectorAll("a,button,span[onclick],div[onclick]")].filter(e =>
                !/DRILLOUT/.test(e.id||'') && /next|prev|page|ptpg|nav|more|last|first/i.test((e.id||'') + (e.title||'') + (e.getAttribute('aria-label')||'') + (e.className||'')))
                .map(e => `${e.tagName}#${e.id} t=${e.title||e.getAttribute('aria-label')||''} h=${(e.getAttribute('href')||e.getAttribute('onclick')||'').slice(0,90)}`).slice(0, 25),
            tail: document.body.innerText.slice(-400)})""")
        print(f"  debug: {info}")
    return [rows.nth(i).inner_text() for i in range(rows.count())]


def read_enrollment(page: Page, index: int, class_nbr: str) -> dict:
    """Open a class's details and read Enrolled/Limit from its Availability tab."""
    submit(page, f"BW_RSLT_NAV_WK_PTPG_NUI_DRILLOUT${index}")
    frame = modal_frame(page, "Class Information")
    if frame is None:
        snap(page, f"no-detail-{class_nbr}")
        return {}
    details = {}
    for _ in range(25):                          # the Details tab opens first: read the room
        try:
            text = frame.inner_text("body")
        except Exception:
            text = ""
        if "Building/Room/Instructor" in text:
            details = en.parse_details(text)
            break
        page.wait_for_timeout(300)
    try:
        frame.locator("label", has_text=re.compile(r"^\s*Availability\s*$")).first.click(timeout=10_000)
    except Exception:
        frame.get_by_text("Availability", exact=True).first.click(timeout=10_000)
    text = ""
    for _ in range(40):
        page.wait_for_timeout(300)
        try:
            text = frame.inner_text("body")
        except Exception:
            frame = modal_frame(page, "Enrolled/Limit", 5) or frame
            continue
        if "Enrolled/Limit" in text and re.search(r"\d+\s*/\s*\d+", text.split("Enrolled/Limit", 1)[1]):
            break
    info = en.parse_availability(text, class_nbr)
    info.update({k: v for k, v in details.items() if v})
    try:
        frame.evaluate("() => document.getElementById('#ICCancel').click()")
    except Exception:
        page.keyboard.press("Escape")
    for _ in range(30):                          # wait for the modal to close
        if not any("Class Information" in _safe_text(f) for f in page.frames if f != page.main_frame):
            break
        page.wait_for_timeout(300)
    settle(page, 200)
    return info


def _safe_text(frame) -> str:
    try:
        return frame.inner_text("body")
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------
def collect_term(page: Page, term: str) -> list[dict] | None:
    if not choose_term(page, term):
        print(f"{term}: no classes posted yet.")
        return None
    sections = []
    for subject in config.ALL_SUBJECTS:
        try:
            rows = search_subject(page, subject)
        except Exception as exc:
            print(f"{term} {subject}: {exc}")
            raise
        print(f"{term} {subject}: {len(rows)} sections")
        for i, text in enumerate(rows):
            row = en.parse_result_row(text)
            if row is None:
                print(f"  could not read row {i}: {text[:80]!r}")
                continue
            if row["subject"] != subject:        # a search can match cross-listed classes
                continue
            if any(s["class_nbr"] == row["class_nbr"] for s in sections):
                continue                         # the results list can repeat a section
            info = {}
            for attempt in range(2):
                try:
                    info = read_enrollment(page, i, row["class_nbr"])
                    if info.get("enrolled") is not None:
                        break
                except Exception as exc:
                    print(f"  {row['course']}-{row['section']}: retry after {exc}")
                    dismiss_message(page)
            if info.get("enrolled") is None:
                print(f"  {row['course']}-{row['section']} ({row['class_nbr']}): enrollment not read")
            row.update({k: v for k, v in info.items() if v is not None})
            sections.append(row)
    return sections


def pick_targets(mode: str, only: str | None, listed: list[str], terms: dict) -> list[str]:
    """Which semesters this run collects."""
    if only:
        return [t for t in listed if t == only]
    daily = [t for t in listed if en.should_collect(t, terms, TODAY)]
    if mode == "final":
        return [t for t in listed if en.needs_final(t, terms, TODAY) and not store.has_final(t)]
    if mode == "retry":
        failed = {f["term"] for f in store.pending_failures()}
        if config.LAST_RUN_FILE.exists():
            failed |= set(json.loads(config.LAST_RUN_FILE.read_text()).get("failed", []))
        if "class search" in failed:
            return daily
        return [t for t in listed if t in failed]
    return daily


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if a]
    mode = "daily"
    if args and args[0].startswith("--"):
        mode = args.pop(0)[2:]
    only = args[0] if args else None
    terms = en.load_terms()
    targets: list[str] = []
    try:
        failures, targets = _run(mode, only, terms)
    except Exception as exc:                     # the class search is down or changed
        print(f"The class search could not be read: {exc}")
        failures = ["class search"]
        store.record_failure("class search", STAMP, exc, job=mode)
    en.save_terms(terms)
    for term, info in terms.items():
        if term in CHANGED:
            store.save_term(term, info)
    config.LAST_RUN_FILE.write_text(json.dumps({
        "date": STAMP, "mode": mode, "collected": targets, "failed": failures}, indent=2) + "\n")
    return 1 if failures else 0


CHANGED: set[str] = set()     # terms whose enrollment changed this run (written to Firebase)
COMPARE = ["class_nbr", "enrolled", "capacity", "status", "location", "days", "start_time"]


def enrollment_changed(hist) -> bool:
    """True when this run's sections differ from the previous run's (or there is none)."""
    stamps = sorted(hist["date"].unique())
    if len(stamps) < 2:
        return True
    cols = [c for c in COMPARE if c in hist.columns]
    cur, prev = (hist[hist["date"] == d][cols].drop_duplicates("class_nbr").astype(str)
                 .sort_values("class_nbr").reset_index(drop=True) for d in (stamps[-1], stamps[-2]))
    return not cur.equals(prev)


def _run(mode: str, only: str | None, terms: dict) -> tuple[list[str], list[str]]:
    failures: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not os.environ.get("HEADFUL"))
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"))
        page.set_default_timeout(30_000)
        page.goto(config.SEARCH_URL, wait_until="domcontentloaded", timeout=90_000)
        settle(page, 1500)
        dismiss_message(page)
        listed = [name for name, _ in list_terms(page)]
        print("Terms in the class search:", ", ".join(listed))
        for name in listed:
            if en.tracked(name):
                terms.setdefault(name, {"available": False, "first_seen": TODAY.isoformat()})
        targets = pick_targets(mode, only, listed, terms)
        print(f"Mode {mode}: collecting {', '.join(targets) or 'nothing'}")
        for term in sorted(targets, key=en.term_key):
            try:
                sections = collect_term(page, term)
            except Exception as exc:
                failures.append(term)
                print(f"{term}: failed: {exc}")
                store.record_failure(term, STAMP, exc, job=mode)
                snap(page, f"failed-{en.term_slug(term)}")
                page.goto(config.SEARCH_URL, wait_until="domcontentloaded", timeout=90_000)
                settle(page, 1500)
                dismiss_message(page)
                continue
            info = terms[term]
            info["last_checked"] = TODAY.isoformat()
            if not sections:
                continue
            if not info.get("available"):
                info["available"] = True
                info["classes_posted"] = TODAY.isoformat()
            hist = en.save_snapshot(term, STAMP, sections)
            today = en.snapshot(hist)
            ends = [e for e in today["end"].dropna() if e]
            starts = [s for s in today["start"].dropna() if s]
            info["first_class_day"] = min(starts) if starts else None
            info["last_class_day"] = max(ends) if ends else None
            t = en.totals(en.afise(today))              # AFISE subjects only
            tx = en.totals(en.extra(today))             # PHIS and PHIT, kept separate
            info.update({"sections": t["sections"], "enrolled": t["enrolled"],
                         "capacity": t["capacity"], "last_snapshot": STAMP,
                         "phis_phit_sections": tx["sections"], "phis_phit_enrolled": tx["enrolled"]})
            kind = "final" if mode == "final" else "daily"
            if mode == "final" or enrollment_changed(hist):
                store.save_snapshot(term, STAMP, today, kind=kind)
                CHANGED.add(term)
            else:
                print(f"{term}: no change since the last run; Firebase not updated.")
            if mode == "final":
                en.save_final(term, STAMP, today)
                store.save_final(term, STAMP, today, info)
                info.update({"final_stamp": STAMP, "final_enrolled": t["enrolled"],
                             "final_capacity": t["capacity"], "final_sections": t["sections"]})
            resolved = store.resolve_failures(term, STAMP)
            missing = int(today["enrolled"].isna().sum())
            print(f"{term}: AFISE {t['sections']} sections, {t['enrolled']} enrolled of {t['capacity']}; "
                  f"PHIS/PHIT {tx['sections']} sections, {tx['enrolled']} enrolled"
                  + (f" ({missing} sections without enrollment)" if missing else "")
                  + (" [final]" if mode == "final" else "")
                  + (f"; {resolved} earlier failure(s) resolved" if resolved else ""))
        browser.close()
    return failures, targets


if __name__ == "__main__":
    sys.exit(main(sys.argv))
