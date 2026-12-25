"""Parsing, storage, and comparison of class enrollment snapshots (no browser here).

The collector (collect.py) reads Bowie State's class search and hands the page text to
the parsers below. Each day's sections are appended to the term's history file, so the
dashboard and the email can compare any two days.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path

import pandas as pd

import config

# ---------------------------------------------------------------------------
# Terms
# ---------------------------------------------------------------------------
TERM_RE = re.compile(r"^(Winter|Spring|Summer|Fall)\s+(\d{4})$")


def parse_term(name: str) -> tuple[str, int] | None:
    m = TERM_RE.match(name.strip())
    return (m.group(1), int(m.group(2))) if m else None


def term_key(name: str) -> tuple[int, int]:
    """Sort key: year, then season within the year."""
    p = parse_term(name)
    return (p[1], config.SEASON_ORDER[p[0]]) if p else (0, 0)


def term_slug(name: str) -> str:
    season, year = parse_term(name)
    return f"{year}-{season.lower()}"


def tracked(name: str) -> bool:
    p = parse_term(name)
    return bool(p) and p[0] in config.SEASONS


def load_terms() -> dict:
    if config.TERMS_FILE.exists():
        return json.loads(config.TERMS_FILE.read_text())
    return {}


def save_terms(terms: dict) -> None:
    config.TERMS_FILE.parent.mkdir(parents=True, exist_ok=True)
    ordered = dict(sorted(terms.items(), key=lambda kv: term_key(kv[0])))
    config.TERMS_FILE.write_text(json.dumps(ordered, indent=2) + "\n")


def should_collect(name: str, terms: dict, today: date) -> bool:
    """Collect a tracked term until two weeks after its last class ends."""
    if not tracked(name):
        return False
    info = terms.get(name, {})
    last_day = info.get("last_class_day")
    if last_day:
        ended = (today - date.fromisoformat(last_day)).days
        return ended <= config.STOP_AFTER_END_DAYS
    return True


def needs_final(name: str, terms: dict, today: date) -> bool:
    """A semester gets its final collection once, the first run after its last class day."""
    info = terms.get(name, {})
    last_day = info.get("last_class_day")
    return (tracked(name) and bool(last_day) and not info.get("final_stamp")
            and today > date.fromisoformat(last_day))


def default_term(terms: dict) -> str | None:
    """The newest term that has classes posted: the dashboard opens on it, so it moves
    to the next semester as soon as that semester's classes appear."""
    available = [t for t, info in terms.items() if info.get("available")]
    return max(available, key=term_key) if available else None


# ---------------------------------------------------------------------------
# Parsing the class search pages
# ---------------------------------------------------------------------------
HEAD_RE = re.compile(r"^([A-Z]{2,5})\s+(\S+?):\s*(.*)$")
COMP_RE = re.compile(r"^(.*?)\s*\(([\d.]+)\s+units?\)\s*(Open|Closed|Wait List)?\s*$", re.I)
SECT_RE = re.compile(r"Section\s+(\S+)\s*/\s*Class Nbr\s+(\d+)\s*(?:/\s*(.*))?$", re.I)
DATES_RE = re.compile(r"(\d{2}/\d{2}/\d{4})\s*-\s*(\d{2}/\d{2}/\d{4})")
COUNT_RE = re.compile(r"(\d+)\s+results?\b", re.I)


def _iso(us_date: str) -> str:
    return datetime.strptime(us_date, "%m/%d/%Y").date().isoformat()


def parse_count(page_text: str) -> int:
    m = COUNT_RE.search(page_text)
    return int(m.group(1)) if m else 0


def parse_result_row(text: str) -> dict | None:
    """One row of the search results, for example:

        BUIS 260: Computer App In Business
        Lecture (3.00 units) Open
        Section 001 / Class Nbr 2143 / 15 Week Regular
        Mon Wed Fri : 9:00 AM-9:50 AM
        01/25/2027 - 05/10/2027
        H Haughton
    """
    lines = [l.strip() for l in text.replace("\t", "\n").splitlines() if l.strip()]
    if not lines:
        return None
    head = HEAD_RE.match(lines[0])
    if not head:
        return None
    row = {"subject": head.group(1), "catalog": head.group(2),
           "course": f"{head.group(1)} {head.group(2)}", "title": head.group(3).strip(),
           "component": "", "units": None, "status": "", "section": "", "class_nbr": "",
           "session": "", "meetings": "", "start": "", "end": "", "instructor": ""}
    meetings, rest = [], []
    for line in lines[1:]:
        if (m := COMP_RE.match(line)) and not row["component"]:
            row["component"] = m.group(1).strip()
            row["units"] = float(m.group(2))
            row["status"] = (m.group(3) or "").title().replace("Wait list", "Wait List")
        elif (m := SECT_RE.search(line)) and not row["class_nbr"]:
            row["section"], row["class_nbr"] = m.group(1), m.group(2)
            row["session"] = (m.group(3) or "").strip()
        elif (m := DATES_RE.search(line)) and not row["start"]:
            row["start"], row["end"] = _iso(m.group(1)), _iso(m.group(2))
        elif row["class_nbr"] and not row["start"]:
            meetings.append(line)               # days and times sit between section and dates
        else:
            rest.append(line)
    row["meetings"] = "; ".join(meetings)
    row["instructor"] = rest[-1] if rest else ""
    return row


AVAIL_ROW_RE = re.compile(
    r"([A-Z]{2,5}\s+\S+)\s*\((\d+)\)\s+(.*?)\s+(Open|Closed|Wait List)\s+(\d+)\s*/\s*(\d+)",
    re.I | re.S)
WAIT_RE = re.compile(r"Wait\s*List\s*(?:Capacity|Total)?.*?(\d+)\s*/\s*(\d+)", re.I | re.S)


def parse_availability(text: str, class_nbr: str) -> dict:
    """The Availability tab of a class: enrolled and limit for this class number.

    Combined sections list each member class; the row for this class number wins.
    """
    flat = re.sub(r"\s+", " ", text)
    part = flat.split("Enrolled/Limit", 1)[1] if "Enrolled/Limit" in flat else flat
    rows = AVAIL_ROW_RE.findall(part)
    pick = next((r for r in rows if r[1] == str(class_nbr)), rows[0] if rows else None)
    out = {"enrolled": None, "capacity": None, "waitlist": None, "waitlist_capacity": None}
    if pick:
        out["enrolled"], out["capacity"] = int(pick[4]), int(pick[5])
        if not out.get("status"):
            out["status"] = pick[3].title().replace("Wait list", "Wait List")
    if "Wait List" in part:
        tail = part.split("Wait List Capacity", 1)[1] if "Wait List Capacity" in part else ""
        if tail and (m := re.search(r"(\d+)\s*/\s*(\d+)", tail)):
            out["waitlist"], out["waitlist_capacity"] = int(m.group(1)), int(m.group(2))
    return out


DETAIL_DATE_RE = re.compile(r"Last Date to Enroll\s*(\d{2}/\d{2}/\d{4})", re.I)
ONLINE_RE = re.compile(r"on-?line", re.I)


BUILDING_ALIASES = {                       # the class search spells some buildings two ways
    "business & grad studies": "Business and Grad Studies",
    "business and grad studies": "Business and Grad Studies",
    "mlkc": "Martin Luther King Jr Center",
    "martin luther king jr ctr": "Martin Luther King Jr Center",
}
ROOM_RE = re.compile(r"^(.*?)[\s-]+([A-Z]{0,2}\d{3,4}[A-Z]?)$")


def split_location(loc: str) -> tuple[str, str]:
    """'Business & Grad Studies-L3216' -> ('Business and Grad Studies', 'L3216');
    'MLKC 3309' -> ('Martin Luther King Jr Center', '3309'); online and unassigned rooms
    keep a label as the building and have no room."""
    loc = (loc or "").strip()
    if not loc or loc.upper() in ("TBA", "TO BE ANNOUNCED"):
        return "Not assigned yet", ""
    if ONLINE_RE.search(loc):
        return "Online", ""
    m = ROOM_RE.match(loc)
    if m:
        building = m.group(1).strip()
        return BUILDING_ALIASES.get(building.lower(), building), m.group(2)
    return BUILDING_ALIASES.get(loc.lower(), loc), ""


def parse_details(text: str) -> dict:
    """The Details tab of a class: where it meets, and the last day to enroll.

    The meeting block reads (one group per meeting pattern):
        Mon Wed Fri : 9:00 AM-9:50 AM   8/24/2026 - 12/8/2026   Business & Grad Studies-L3216
        Instructor: ...
    """
    out = {"location": None, "building": None, "room": None, "last_day_to_enroll": None,
           "instruction_mode": None}
    if m := re.search(r"Instruction Mode\s*:?\s*\n?\s*([A-Za-z][^\n\t]{1,40})", text):
        out["instruction_mode"] = m.group(1).strip()
    if "Building/Room/Instructor" not in text:
        return out
    block = text.split("Building/Room/Instructor", 1)[1].split("Final Exam", 1)[0]
    lines = [l.strip() for l in block.replace("\t", "\n").splitlines() if l.strip()]
    locs = []
    for i, line in enumerate(lines):
        if re.match(r"\d{1,2}/\d{1,2}/\d{4}\s*-\s*\d{1,2}/\d{1,2}/\d{4}", line):
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            if nxt and not nxt.lower().startswith("instructor"):
                locs.append(nxt)
    if any("see topic" in l.lower() for l in locs):
        # Special-topics classes list the room after the instructor line instead.
        after = [l for j, l in enumerate(lines) if j > 0 and lines[j - 1].lower().startswith("instructor")
                 and not l.lower().startswith("instructor")]
        locs = [l for l in locs if "see topic" not in l.lower()] + after or ["Not listed"]
    locs = list(dict.fromkeys(locs))                       # keep order, drop repeats
    if locs:
        out["location"] = "; ".join(locs)
        # Prefer a real room when a class lists both a room and online/TBA.
        parts = [split_location(l) for l in locs]
        out["building"], out["room"] = next((p for p in parts if p[1]), parts[0])
    if m := DETAIL_DATE_RE.search(text):
        out["last_day_to_enroll"] = _iso(m.group(1))
    return out


# ---------------------------------------------------------------------------
# History files
# ---------------------------------------------------------------------------
def history_path(term: str) -> Path:
    return config.TERMS_DIR / f"{term_slug(term)}.csv"


def load_history(term: str) -> pd.DataFrame:
    path = history_path(term)
    if not path.exists():
        return pd.DataFrame(columns=config.COLUMNS)
    df = pd.read_csv(path, dtype={"class_nbr": str, "section": str, "catalog": str,
                                  "room": str, "location": str, "building": str})
    for col in config.COLUMNS:                   # older files lack the newer columns
        if col not in df:
            df[col] = None
    for col in ("enrolled", "capacity", "waitlist", "waitlist_capacity"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def save_snapshot(term: str, day: str, sections: list[dict]) -> pd.DataFrame:
    """Add today's sections to the term's history, replacing an earlier run from today."""
    hist = load_history(term)
    hist = hist[hist["date"] != day]
    new = pd.DataFrame(sections)
    new["date"], new["term"] = day, term
    for col in config.COLUMNS:
        if col not in new:
            new[col] = None
    out = pd.concat([hist, new[config.COLUMNS]], ignore_index=True) if len(hist) else new[config.COLUMNS]
    out = out.sort_values(["date", "subject", "catalog", "section"], kind="stable")
    path = history_path(term)
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False)
    return out


def finals_path(term: str) -> Path:
    return config.DATA_DIR / "finals" / f"{term_slug(term)}.csv"


def save_final(term: str, stamp: str, snap: pd.DataFrame) -> None:
    """Keep a semester's final enrollment in data/finals/ as well (a copy beside Firebase)."""
    path = finals_path(term)
    path.parent.mkdir(parents=True, exist_ok=True)
    out = snap.copy()
    out["date"] = stamp
    out[config.COLUMNS].to_csv(path, index=False)


def load_finals() -> pd.DataFrame:
    """Every semester's final enrollment, one row per section, for comparison and prediction."""
    files = sorted((config.DATA_DIR / "finals").glob("*.csv"))
    if not files:
        return pd.DataFrame(columns=config.COLUMNS)
    return pd.concat([pd.read_csv(f, dtype={"class_nbr": str, "section": str, "catalog": str})
                      for f in files], ignore_index=True)


def snapshot(hist: pd.DataFrame, day: str | None = None) -> pd.DataFrame:
    """Sections on one day (the latest by default)."""
    if hist.empty:
        return hist
    day = day or hist["date"].max()
    return hist[hist["date"] == day].copy()


def previous_day(hist: pd.DataFrame, day: str) -> str | None:
    days = sorted(d for d in hist["date"].unique() if d < day)
    return days[-1] if days else None


def day_on_or_before(hist: pd.DataFrame, day: str) -> str | None:
    """Latest snapshot taken on or before a day (snapshots carry a time of day)."""
    days = sorted(d for d in hist["date"].unique() if d[:10] <= day[:10])
    return days[-1] if days else None


def daily_last(hist: pd.DataFrame) -> pd.DataFrame:
    """Keep each calendar day's last snapshot (for day-by-day charts)."""
    if hist.empty:
        return hist
    last = hist.groupby(hist["date"].str[:10])["date"].transform("max")
    out = hist[hist["date"] == last].copy()
    out["date"] = out["date"].str[:10]
    return out


# ---------------------------------------------------------------------------
# Summaries and changes
# ---------------------------------------------------------------------------
def afise(df: pd.DataFrame) -> pd.DataFrame:
    """Only the AFISE subjects (ACCT, BUIS, ECON, FINA, INSS): the basis of every AFISE total."""
    return df[df["subject"].isin(config.SUBJECTS)]


def extra(df: pd.DataFrame) -> pd.DataFrame:
    """PHIS and PHIT, reported separately and never added to AFISE totals."""
    return df[df["subject"].isin(config.EXTRA_SUBJECTS)]


def faculty(df: pd.DataFrame, match: str | None = None) -> pd.DataFrame:
    """Sections taught by one instructor (any subject, PHIS and PHIT included)."""
    match = match or config.FACULTY_MATCH
    return df[df["instructor"].fillna("").str.contains(match, case=False)]


NOT_FACULTY = ("staff", "to be announced", "tba")


TBA = "TBA (instructor not yet assigned)"


def modality(row) -> str:
    """"Online", "Hybrid" or "In person" for one section. Uses the class search's Instruction
    Mode when it was read; otherwise an online room ("On-Line Course") or a section with no
    meeting times counts as online, and a section with set meeting times as in person."""
    mode = str(getattr(row, "instruction_mode", "") or "").lower()
    if mode and mode != "nan":
        if "hybrid" in mode or "blend" in mode:
            return "Hybrid"
        if "online" in mode or "on-line" in mode or "distance" in mode or "web" in mode:
            return "Online"
        return "In person"
    loc = f"{getattr(row, 'location', '') or ''} {getattr(row, 'building', '') or ''}".lower()
    if "on-line" in loc or "online" in loc:
        return "Online"
    return "In person" if is_scheduled(getattr(row, "meetings", "")) else "Online"


def modality_counts(snap: pd.DataFrame) -> dict:
    """Sections by modality: {"In person": n, "Online": n, "Hybrid": n} (zeros left out)."""
    c = pd.Series([modality(r) for r in snap.itertuples()]).value_counts() if len(snap) else pd.Series(dtype=int)
    return {k: int(c[k]) for k in ("In person", "Online", "Hybrid") if k in c}


def is_tba(ins: pd.Series) -> pd.Series:
    """True for sections with no named instructor: blank, "A Staff", "To Be Announced" and the like."""
    i = ins.fillna("").str.strip()
    return (i == "") | i.str.lower().str.contains("|".join(NOT_FACULTY))


def faculty_names(snap: pd.DataFrame) -> list[str]:
    """Instructors listed in a snapshot, by registrations; sections with no named instructor
    are grouped as one TBA entry at the end."""
    keep = snap[~is_tba(snap["instructor"])]
    names = keep.groupby("instructor")["enrolled"].sum().sort_values(ascending=False).index.tolist()
    return names + ([TBA] if is_tba(snap["instructor"]).any() else [])


def by_instructor(df: pd.DataFrame, name: str) -> pd.DataFrame:
    """Sections whose listed instructor is exactly this name (or every unassigned section for TBA)."""
    if name == TBA:
        return df[is_tba(df["instructor"])]
    return df[df["instructor"].fillna("").str.strip() == name]


def totals(snap: pd.DataFrame) -> dict:
    enrolled = int(snap["enrolled"].fillna(0).sum())
    capacity = int(snap["capacity"].fillna(0).sum())
    return {
        "enrolled": enrolled, "capacity": capacity,
        "fill": enrolled / capacity if capacity else None,
        "sections": int(len(snap)), "courses": int(snap["course"].nunique()),
        "open": int((snap["status"] == "Open").sum()),
        "closed": int((snap["status"] == "Closed").sum()),
        "waitlist": int((snap["status"] == "Wait List").sum()),
    }


def by_subject(snap: pd.DataFrame) -> pd.DataFrame:
    g = snap.groupby("subject").agg(enrolled=("enrolled", "sum"), capacity=("capacity", "sum"),
                                    sections=("class_nbr", "count"), courses=("course", "nunique"))
    g = g.reindex([s for s in config.ALL_SUBJECTS if s in g.index] +
                  [s for s in g.index if s not in config.ALL_SUBJECTS])
    g["fill"] = g["enrolled"] / g["capacity"].where(g["capacity"] > 0)
    return g


def by_course(snap: pd.DataFrame) -> pd.DataFrame:
    g = snap.groupby(["subject", "course", "title"], as_index=False).agg(
        enrolled=("enrolled", "sum"), capacity=("capacity", "sum"), sections=("class_nbr", "count"))
    g["fill"] = g["enrolled"] / g["capacity"].where(g["capacity"] > 0)
    return g


def _key(df: pd.DataFrame) -> pd.DataFrame:
    """Sections by class number; a section listed twice in one collection counts once."""
    df = df.dropna(subset=["class_nbr"]).drop_duplicates(subset=["class_nbr"], keep="last")
    return df.set_index("class_nbr")


def section_changes(before: pd.DataFrame, after: pd.DataFrame) -> dict:
    """Every difference between two days: enrollment, limits, status, added and removed."""
    b, a = _key(before), _key(after)
    both = a.index.intersection(b.index)
    moved = []
    for nbr in both:
        rb, ra = b.loc[nbr], a.loc[nbr]
        de = (ra["enrolled"] or 0) - (rb["enrolled"] or 0) if pd.notna(ra["enrolled"]) and pd.notna(rb["enrolled"]) else 0
        dc = (ra["capacity"] or 0) - (rb["capacity"] or 0) if pd.notna(ra["capacity"]) and pd.notna(rb["capacity"]) else 0
        status = (rb["status"], ra["status"]) if rb["status"] != ra["status"] else None
        if de or dc or status:
            moved.append({"class_nbr": nbr, "course": ra["course"], "section": ra["section"],
                          "title": ra["title"], "subject": ra["subject"],
                          "before": rb["enrolled"], "after": ra["enrolled"], "change": de,
                          "capacity_before": rb["capacity"], "capacity": ra["capacity"],
                          "capacity_change": dc, "status": status})
    added = a.loc[a.index.difference(b.index)].reset_index().to_dict("records")
    removed = b.loc[b.index.difference(a.index)].reset_index().to_dict("records")
    moved.sort(key=lambda r: (-abs(r["change"]), r["course"]))
    return {"changed": moved, "added": added, "removed": removed}


def course_changes(before: pd.DataFrame, after: pd.DataFrame) -> pd.DataFrame:
    """Enrollment change per course (all sections together) between two days."""
    cb = by_course(before).set_index("course")["enrolled"] if len(before) else pd.Series(dtype=float)
    ca = by_course(after).set_index(["course"])
    out = ca[["subject", "title", "enrolled", "capacity"]].copy()
    out["before"] = cb.reindex(out.index).fillna(0)
    out["change"] = out["enrolled"] - out["before"]
    out["pct"] = out["change"] / out["before"].where(out["before"] > 0)
    return out.reset_index().sort_values("change", ascending=False)


# ---------------------------------------------------------------------------
# Derived measures for the growth and planning views
# ---------------------------------------------------------------------------
LEVELS = ["100s", "200s", "300s", "400s", "Graduate (500+)"]
TIME_BLOCKS = ["Before 10 AM", "10 AM–12 PM", "12–2 PM", "2–4 PM", "4–6 PM", "6 PM and later"]
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
_TIME_RE = re.compile(r"(\d{1,2}):(\d{2})\s*(AM|PM)", re.I)


def level(catalog) -> str | None:
    m = re.match(r"(\d)", str(catalog))
    if not m:
        return None
    d = int(m.group(1))
    return "Graduate (500+)" if d >= 5 else (f"{d}00s" if d >= 1 else None)


def start_hour(meetings) -> float | None:
    m = _TIME_RE.search(str(meetings))
    if not m:
        return None
    h = int(m.group(1)) % 12 + (12 if m.group(3).upper() == "PM" else 0)
    return h + int(m.group(2)) / 60


_SPAN_RE = re.compile(r"(\d{1,2}):(\d{2})\s*([AP]M)\s*-\s*(\d{1,2}):(\d{2})\s*([AP]M)", re.I)
HOURS = list(range(8, 22))                         # 8 AM to the 9 PM hour


def hour_label(h: int) -> str:
    return f"{h % 12 or 12} {'AM' if h < 12 else 'PM'}"


def meeting_span(meetings) -> tuple[int, int] | None:
    """Start and end of a meeting in minutes after midnight, e.g. 11:00 AM-11:50 AM -> (660, 710)."""
    m = _SPAN_RE.search(str(meetings))
    if not m:
        return None
    def mins(h, mi, ap):
        return (int(h) % 12 + (12 if ap.upper() == "PM" else 0)) * 60 + int(mi)
    return mins(*m.group(1, 2, 3)), mins(*m.group(4, 5, 6))


def hour_grid(snap: pd.DataFrame, rows: list[str], day: str | None = None, by: str = "subject",
              value: str = "sections") -> pd.DataFrame:
    """Rows (subjects, or weekdays when by="day") x hour of day: sections in session, counting
    each meeting day once (a Mon/Wed/Fri class counts three times across the week), or the
    registrations in those sections when value="enrolled"."""
    grid = pd.DataFrame(0.0, index=rows, columns=[hour_label(h) for h in HOURS])
    for r in snap.itertuples():
        span = meeting_span(r.meetings)
        if span is None:
            continue
        days = [d for d in meeting_days(r.meetings) if day is None or d == day]
        w = (r.enrolled if pd.notna(r.enrolled) else 0) if value == "enrolled" else 1
        for d in days:
            key = d if by == "day" else getattr(r, by)
            if key not in grid.index:
                continue
            for h in HOURS:
                if span[0] < (h + 1) * 60 and span[1] > h * 60:
                    grid.loc[key, hour_label(h)] += w
    return grid


def time_block(meetings) -> str | None:
    h = start_hour(meetings)
    if h is None:
        return None
    for limit, name in ((10, TIME_BLOCKS[0]), (12, TIME_BLOCKS[1]), (14, TIME_BLOCKS[2]),
                        (16, TIME_BLOCKS[3]), (18, TIME_BLOCKS[4])):
        if h < limit:
            return name
    return TIME_BLOCKS[5]


def meeting_days(meetings) -> list[str]:
    return [d for d in WEEKDAYS if re.search(rf"\b{d}\b", str(meetings))]


def is_scheduled(meetings) -> bool:
    return start_hour(meetings) is not None


def credit_hours(snap: pd.DataFrame) -> pd.Series:
    """Student credit hours per subject: seats taken x course units."""
    units = pd.to_numeric(snap["units"], errors="coerce").fillna(3.0)
    return (snap["enrolled"].fillna(0) * units).groupby(snap["subject"]).sum()


def subject_series(hist: pd.DataFrame, value: str = "enrolled") -> pd.DataFrame:
    """Day-by-day totals per subject (each day's last collection): rows dates, columns subjects.

    value: "enrolled", "capacity", or "fill" (enrolled / capacity)."""
    daily = daily_last(hist)
    if daily.empty:
        return pd.DataFrame()
    g = daily.groupby(["date", "subject"])[["enrolled", "capacity"]].sum()
    if value == "fill":
        out = (g["enrolled"] / g["capacity"].where(g["capacity"] > 0)).unstack()
    else:
        out = g[value].unstack(fill_value=0)
    return out[[s for s in config.ALL_SUBJECTS if s in out.columns]]


def days_before_start(day: str, first_class_day: str | None) -> int | None:
    if not first_class_day:
        return None
    return (date.fromisoformat(first_class_day) - date.fromisoformat(str(day)[:10])).days


def at_same_point(hist: pd.DataFrame, first_class_day: str | None, days_before: int) -> pd.Series | None:
    """Seats per subject in a semester the given number of days before its classes started
    (the last collection on or before that point), or None when it was not collected then."""
    if not first_class_day or hist.empty:
        return None
    target = (date.fromisoformat(first_class_day) - pd.Timedelta(days=days_before).to_pytimedelta())
    stamp = day_on_or_before(hist, target.isoformat())
    if stamp is None or abs((date.fromisoformat(stamp[:10]) - target).days) > 3:
        return None
    return by_subject(snapshot(hist, stamp))["enrolled"]


def sections_to_watch(snap: pd.DataFrame, small: int = 8) -> dict[str, pd.DataFrame]:
    """Full or wait-listed sections (demand for another section) and small sections."""
    s = snap.copy()
    s["fill"] = s["enrolled"] / s["capacity"].where(s["capacity"] > 0)
    full = s[(s["status"] != "Open") | (s["fill"] >= 1)]
    low = s[(s["enrolled"].fillna(0) < small) & s["meetings"].map(is_scheduled)]
    cols = ["course", "section", "title", "status", "enrolled", "capacity", "fill", "meetings"]
    return {"full": full.sort_values("fill", ascending=False)[cols],
            "small": low.sort_values("enrolled")[cols]}


# ---------------------------------------------------------------------------
# University-wide registrations (every subject), kept apart from the AFISE data
# ---------------------------------------------------------------------------
def load_university(term: str) -> pd.DataFrame:
    """Daily totals per subject for the whole university: date, term, subject, sections,
    enrolled, capacity. Empty until the all-subjects collection has run for the term."""
    path = config.DATA_DIR / "university" / f"{term_slug(term)}.csv"
    if not path.exists():
        return pd.DataFrame(columns=["date", "term", "subject", "sections", "enrolled", "capacity"])
    return pd.read_csv(path)


def load_university_sections(term: str) -> pd.DataFrame:
    """The latest copy of every section in the university (all subjects) with its meeting times.
    Empty until an all-subjects collection that records meeting times has run for the term."""
    path = config.DATA_DIR / "university" / "sections" / f"{term_slug(term)}.csv"
    if not path.exists():
        return pd.DataFrame(columns=["term", "subject", "catalog", "class_nbr", "section", "component",
                                     "meetings", "units", "enrolled", "capacity"])
    return pd.read_csv(path, dtype={"class_nbr": str, "catalog": str, "section": str})


def load_university_sections_prev(term: str) -> pd.DataFrame:
    """The previous day's copy of every university section (kept by the all-subjects collection),
    for comparing sections from one collection to the next. Empty until two days have run."""
    path = config.DATA_DIR / "university" / "sections" / f"{term_slug(term)}-prev.csv"
    if not path.exists():
        return pd.DataFrame(columns=["term", "subject", "catalog", "class_nbr", "section", "enrolled", "capacity"])
    return pd.read_csv(path, dtype={"class_nbr": str, "catalog": str, "section": str})


def university_subjects(term: str, include_afise: bool = False) -> pd.DataFrame:
    """Every subject outside AFISE, PHIS and PHIT (all of them with include_afise) on the latest all-subjects collection day, with its
    share of the whole university's registrations and credit hours (the shares use the university
    total, AFISE included)."""
    path = config.DATA_DIR / "university" / f"{term_slug(term)}.csv"
    cols = ["subject", "sections", "enrolled", "capacity", "credit_hours", "fill", "reg_share", "ch_share", "date"]
    empty = pd.DataFrame(columns=cols + (["afise"] if include_afise else []))
    if not path.exists():
        return empty
    u = pd.read_csv(path)
    if u.empty:
        return empty
    day = u["date"].max()
    u = u[u["date"] == day].copy()
    tot_e, tot_ch = u["enrolled"].sum(), u["credit_hours"].sum()
    skip = set() if include_afise else set(config.SUBJECTS) | set(config.EXTRA_SUBJECTS)
    o = u[~u["subject"].isin(skip)].copy()
    o["afise"] = o["subject"].isin(config.SUBJECTS)
    o["fill"] = o["enrolled"] / o["capacity"].where(o["capacity"] > 0)
    o["reg_share"] = o["enrolled"] / tot_e * 100 if tot_e else float("nan")
    o["ch_share"] = o["credit_hours"] / tot_ch * 100 if tot_ch else float("nan")
    return o.sort_values("enrolled", ascending=False)[cols + (["afise"] if include_afise else [])].reset_index(drop=True)


UNI_AFISE = "AFISE (all six subjects)"
UNI_OTHER = "All other subjects"


def university_groups(secs: pd.DataFrame, top: int = 15) -> tuple[pd.DataFrame, list[str]]:
    """Rows for the university schedule: AFISE as one group, the busiest other subjects by
    sections with set meeting times, and the rest as one group. Returns the sections with a
    "group" column and the row order."""
    s = secs.copy()
    timed = s[s["meetings"].map(lambda m: meeting_span(m) is not None)]
    others = timed[~timed["subject"].isin(config.SUBJECTS)]["subject"].value_counts()
    keep = list(others.index[:top])
    s["group"] = [UNI_AFISE if x in config.SUBJECTS else (x if x in keep else UNI_OTHER) for x in s["subject"]]
    order = [UNI_AFISE] + keep + ([UNI_OTHER] if len(others) > top else [])
    return s, order


def university_share(term: str, hist: pd.DataFrame) -> pd.DataFrame:
    """For each day of university data: university registrations, AFISE registrations from
    the AFISE collection that day (last run on or before it), and AFISE's share."""
    uni = load_university(term)
    if uni.empty:
        return pd.DataFrame(columns=["date", "university", "afise", "share", "uni_ch", "afise_ch", "ch_share"])
    out = []
    for day, g in uni.groupby("date"):
        total = float(g["enrolled"].sum())
        a = afise(hist)
        a = a[a["date"].astype(str).str[:10] <= str(day)]
        if a.empty or not total:
            continue
        last = a[a["date"] == a["date"].max()].drop_duplicates("class_nbr")
        mine = float(last["enrolled"].fillna(0).sum())
        uni_ch = float(g["credit_hours"].sum()) if "credit_hours" in g and g["credit_hours"].notna().any() else None
        my_ch = float(credit_hours(last).sum())
        by_e = last.groupby("subject")["enrolled"].sum()
        by_ch = credit_hours(last)
        row = {"date": str(day), "university": total, "afise": mine, "share": mine / total,
               "uni_ch": uni_ch, "afise_ch": my_ch, "ch_share": (my_ch / uni_ch) if uni_ch else None}
        for subj in config.SUBJECTS:                 # per subject, so the page can total any selection
            row[f"e_{subj}"] = float(by_e.get(subj, 0) or 0)
            row[f"ch_{subj}"] = float(by_ch.get(subj, 0) or 0)
        out.append(row)
    return pd.DataFrame(out)
