"""Build the fast, pre-built AFISE dashboard page (docs/index.html).

The page carries the latest data inside it and draws every chart in the visitor's browser
with D3 (the same chart code as the Streamlit app), so it opens in a second or two with no
Python in the browser. It is rebuilt after every collection and published on Firebase
Hosting and GitHub Pages; the Streamlit app remains the full interactive version.

    python build_site.py            writes docs/index.html
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

import config
import d3charts
import enrollment as en

OUT = config.ROOT / "docs" / "index.html"
SHORT_BUILDING = {"Business and Grad Studies": "BGS", "Martin Luther King Jr Center": "MLK"}


def _clean(v):
    if v is None:
        return None
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if hasattr(v, "item"):
        v = v.item()
    return v


def _num(v):
    v = _clean(v)
    try:
        return None if v is None else (int(v) if float(v).is_integer() else round(float(v), 3))
    except (TypeError, ValueError):
        return None


def section_records(snap: pd.DataFrame) -> list[dict]:
    """Each section with the derived fields the page needs (level, time block, days, room)."""
    out = []
    for r in snap.itertuples():
        building, room = (r.building if isinstance(r.building, str) else None), (r.room if isinstance(r.room, str) else "")
        label = f"{SHORT_BUILDING.get(building, building)} {room}" if room else ""
        out.append({
            "s": r.subject, "cat": str(r.catalog), "c": r.course, "t": r.title, "sec": str(r.section),
            "n": str(r.class_nbr), "st": r.status or "", "u": _num(r.units), "m": r.meetings if isinstance(r.meetings, str) else "",
            "ins": r.instructor if isinstance(r.instructor, str) else "",
            "ins2": "TBA" if en.is_tba(pd.Series([r.instructor])).iloc[0] else r.instructor,
            "e": _num(r.enrolled), "cap": _num(r.capacity),
            "lv": en.level(r.catalog), "blk": en.time_block(r.meetings), "d": en.meeting_days(r.meetings),
            "sch": en.is_scheduled(r.meetings), "b": building, "r": label,
            "loc": r.location if isinstance(r.location, str) else "", "sess": r.session if isinstance(r.session, str) else "",
            "mod": en.modality(r), "span": en.meeting_span(r.meetings),
        })
    return out


def _college_payload(snap: pd.DataFrame, prev_snap: pd.DataFrame | None, usec: pd.DataFrame, prev_u: pd.DataFrame,
                     daily: pd.DataFrame, dates: list[str]) -> dict:
    """The College of Business pages. Programs the hourly collection reads (AFISE, and MGMT, MKTG, HURD
    and PUAD once they are collected) come from it, with status, rooms and format; a program the hourly
    collection has not read yet for this semester comes from the all-subjects collection, in the same
    record format, with its status worked out from enrolled vs limit and no room."""
    codes = [s for colleges in config.COLLEGES.values() for s in colleges]
    hourly = set(snap["subject"]) & set(codes)
    out, src = [], {s: "hourly" for s in hourly}
    for r in usec[usec["subject"].isin(set(codes) - hourly)].itertuples() if len(usec) else []:
        meet = r.meetings if isinstance(r.meetings, str) else ""
        ins = r.instructor if isinstance(r.instructor, str) and r.instructor.strip() else ""
        e, cap = _num(r.enrolled), _num(r.capacity)
        title = r.title if isinstance(r.title, str) else ""
        src[r.subject] = "university"
        out.append({
            "s": r.subject, "cat": str(r.catalog), "c": f"{r.subject} {r.catalog}", "t": title, "sec": str(r.section),
            "n": str(r.class_nbr), "st": "Closed" if cap and (e or 0) >= cap else "Open", "u": _num(r.units), "m": meet,
            "ins": ins, "ins2": en.TBA if en.is_tba(pd.Series([ins])).iloc[0] else ins, "e": e, "cap": cap,
            "lv": en.level(r.catalog), "blk": en.time_block(meet), "d": en.meeting_days(meet),
            "sch": en.is_scheduled(meet), "b": None, "r": "", "loc": "", "sess": "",
            "mod": en.modality(r), "span": en.meeting_span(meet), "src": "u",
        })
    # The previous check of each section, for the Changes page (hourly programs from the hourly
    # collection's previous run, the others from the previous all-subjects collection)
    prev = {}
    if prev_snap is not None:
        for r in prev_snap[prev_snap["subject"].isin(hourly)].itertuples():
            prev[str(r.class_nbr)] = [_num(r.enrolled), _num(r.capacity), r.status, r.course, str(r.section), r.title]
    if len(prev_u):
        for r in prev_u[prev_u["subject"].isin(set(codes) - hourly)].itertuples():
            e, cap = _num(r.enrolled), _num(r.capacity)
            prev[str(r.class_nbr)] = [e, cap, "Closed" if cap and (e or 0) >= cap else "Open", f"{r.subject} {r.catalog}",
                                      str(r.section), None if pd.isna(getattr(r, "title", None)) else str(r.title)]
    # Each instructor's registrations in these programs on every hourly collection day
    d = daily[daily["subject"].isin(codes)]
    fac = d.assign(ins=d["instructor"].fillna("").str.strip().where(~en.is_tba(d["instructor"]), en.TBA)
                   ).groupby(["ins", "date"])["enrolled"].sum()
    names = sorted(set(fac.index.get_level_values(0))) if len(fac) else []
    return {"secs": out, "src": src, "prev": prev,
            "uni_prev_date": str(prev_u["date"].iloc[0]) if "date" in prev_u and len(prev_u) else None,
            "fac_daily": {n: [_num(fac.get((n, x), 0)) for x in dates] for n in names}}


def _uni_subjects(term):
    """Every subject outside AFISE, PHIS and PHIT, for the University enrollment tab."""
    u = en.university_subjects(term, include_afise=True)
    if u.empty:
        return None
    return {"date": str(u["date"].iloc[0]),
            "rows": [[r.subject, int(r.sections), int(r.enrolled), int(r.capacity), float(r.credit_hours),
                      None if pd.isna(r.fill) else round(float(r.fill) * 100, 1), round(float(r.reg_share), 2),
                      round(float(r.ch_share), 2), bool(r.afise)] for r in u.itertuples()]}


def _uni_hist(term):
    """Each subject's registrations and credit hours on every all-subjects collection day, for the
    Subject group tab's trend (university totals are the sum over all subjects that day)."""
    u = en.load_university(term)
    if u.empty or "credit_hours" not in u:
        return None
    dates = sorted(u["date"].astype(str).unique())
    e = u.pivot_table(index="subject", columns="date", values="enrolled", aggfunc="sum").reindex(columns=dates)
    ch = u.pivot_table(index="subject", columns="date", values="credit_hours", aggfunc="sum").reindex(columns=dates)
    # Before Dec 25, 2026 the collector read only the first 50 results of a subject, so a subject
    # showing exactly 50 sections on a day may have been undercounted that day.
    capped = {}
    if "sections" in u:
        latest = u[u["date"].astype(str) == dates[-1]].set_index("subject")["sections"]
        for d in dates:
            if d >= "2026-12-25":
                capped[d] = []
                continue
            day = u[u["date"].astype(str) == d].set_index("subject")["sections"]
            capped[d] = sorted(s for s, n in day.items() if n == 50 or latest.get(s, n) >= n + 5)
    return {"dates": dates, "capped": capped,
            "tot_e": [_num(v) for v in e.sum()], "tot_ch": [_num(v) for v in ch.sum()],
            "sec": {k: [_num(v) for v in row] for k, row in
                    u.pivot_table(index="subject", columns="date", values="sections", aggfunc="sum").reindex(columns=dates).iterrows()}
            if "sections" in u else {},
            "e": {k: [_num(v) for v in row] for k, row in e.iterrows()},
            "ch": {k: [_num(v) for v in row] for k, row in ch.iterrows()}}


def _write_ctx(term, latest, snap, hist):
    """Save the chat's data context for this semester (fetched by the page only when someone asks)."""
    import assistant
    _ts = pd.Timestamp(latest)
    day = f"{_ts.strftime('%a, %b')} {_ts.day}, {_ts.year}"
    try:
        txt = assistant.context(term, day, snap, hist, en.load_terms())
    except Exception as e:  # the chat must never break the page build
        txt = f"(context unavailable: {e})"
    d = OUT.parent / "ctx"
    d.mkdir(exist_ok=True)
    (d / f"{en.term_slug(term)}.txt").write_text(txt[:110000], encoding="utf-8")
    try:
        short = assistant.context(term, day, snap, hist, en.load_terms(), full=False)
    except Exception as e:
        short = f"(summary unavailable: {e})"
    (d / f"{en.term_slug(term)}-summary.txt").write_text(short[:40000], encoding="utf-8")
    try:   # course-by-course lines per subject, added to a question that names a subject
        (d / f"{en.term_slug(term)}-courses.json").write_text(json.dumps(assistant.university_courses(term)), encoding="utf-8")
    except Exception as e:
        print(f"courses context skipped: {e}")


def term_payload(term: str, info: dict) -> dict | None:
    hist = en.load_history(term)
    if hist.empty:
        return None
    latest = hist["date"].max()
    prev = en.previous_day(hist, latest)
    week = en.day_on_or_before(hist, (pd.Timestamp(latest) - pd.Timedelta(days=7)).strftime("%Y-%m-%d"))
    snap = en.snapshot(hist, latest)
    _write_ctx(term, latest, snap, hist)
    uni_sched = None
    usec = en.load_university_sections(term)
    if len(usec):
        ug, uorder = en.university_groups(usec)
        timed = [[r.group, en.meeting_days(r.meetings), en.meeting_span(r.meetings), r.subject] for r in ug.itertuples()
                 if en.meeting_span(r.meetings) is not None]
        uni_sched = {"order": uorder, "rows": timed, "n_all": int(usec["class_nbr"].nunique()),
                     "n_subjects": int(usec["subject"].nunique()), "afise": en.UNI_AFISE, "other": en.UNI_OTHER}
    # Every section of every subject, for the pop-up that opens when a subject is clicked
    uni_secs = {}
    for r in usec.itertuples():
        title, ins = getattr(r, "title", None), getattr(r, "instructor", None)
        uni_secs.setdefault(r.subject, []).append([
            str(r.catalog), None if pd.isna(title) else str(title), str(r.section),
            None if pd.isna(r.component) else str(r.component), None if pd.isna(r.meetings) else str(r.meetings),
            _num(r.enrolled), _num(r.capacity), None if ins is None or pd.isna(ins) or not str(ins).strip() else str(ins),
            str(r.class_nbr)])
    # The previous day's sections, keyed by class number, for the University Changes tab
    prev_u = en.load_university_sections_prev(term)
    uni_prev = {"date": str(prev_u["date"].iloc[0]) if "date" in prev_u and len(prev_u) else None,
                "rows": {str(r.class_nbr): [r.subject, str(r.catalog), str(r.section), _num(r.enrolled), _num(r.capacity),
                                            None if pd.isna(getattr(r, "title", None)) else str(r.title)]
                         for r in prev_u.itertuples()}} if len(prev_u) else None
    daily = en.daily_last(hist)
    dates = sorted(daily["date"].unique())
    by = daily.groupby(["date", "subject"])[["enrolled", "capacity"]].sum()
    subj_series = {}
    for s in config.ALL_SUBJECTS:
        subj_series[s] = {
            "e": [_num(by["enrolled"].get((d, s), 0)) for d in dates],
            "cap": [_num(by["capacity"].get((d, s), 0)) for d in dates],
        }
    status = daily.groupby(["date", "status", "subject"])["class_nbr"].count()
    status_series = {}
    for (d, stt, s), n in status.items():
        status_series.setdefault(stt, {}).setdefault(s, [0] * len(dates))[dates.index(d)] = int(n)
    cd = daily.groupby(["course", "date"])["enrolled"].sum().unstack()
    cd = cd.reindex(columns=dates[-30:])
    course_daily = {c: [_num(v) for v in row] for c, row in cd.iterrows()}
    # Per-section daily registrations for every hourly-tracked class (AFISE, PHIS/PHIT, and any tracked CoB subject)
    sd = daily.pivot_table(index="class_nbr", columns="date", values="enrolled", aggfunc="last").reindex(columns=dates).fillna(0)
    sec_daily = {str(k): [_num(v) for v in row] for k, row in sd.iterrows()}
    # AFISE Faculty covers AFISE, PHIS and PHIT only; College of Business programs have their own page
    af_daily = daily[daily["subject"].isin(set(config.SUBJECTS) | set(config.EXTRA_SUBJECTS))]
    fac = af_daily.assign(ins=af_daily["instructor"].fillna("").str.strip().where(~en.is_tba(af_daily["instructor"]), en.TBA)
                          ).groupby(["ins", "date"])["enrolled"].sum()
    fac_names = en.faculty_names(snap[snap["subject"].isin(set(config.SUBJECTS) | set(config.EXTRA_SUBJECTS))])
    payload = {
        "uni_sched": uni_sched,
        "uni_subj": _uni_subjects(term),
        "uni_secs": uni_secs,
        "uni_hist": _uni_hist(term),
        "uni_prev": uni_prev,
        "uni_secs_date": str(usec["date"].iloc[0]) if "date" in usec and len(usec) else None,
        "name": term, "slug": en.term_slug(term), "info": {k: _clean(v) for k, v in info.items()},
        "latest": latest, "prev": prev, "week": week if week != latest else None,
        "sections": section_records(snap),
        "prev_sections": ({r.class_nbr: [_num(r.enrolled), _num(r.capacity), r.status, r.course, str(r.section), r.title]
                           for r in en.snapshot(hist, prev).itertuples()} if prev else {}),
        "week_course": ({c: _num(v) for c, v in en.snapshot(hist, week).groupby("course")["enrolled"].sum().items()}
                        if week and week != latest else {}),
        "dates": dates, "subj": subj_series, "status": status_series,
        "course_dates": dates[-30:], "course_daily": course_daily,
        "sec_daily": sec_daily,
        "fac_names": fac_names, "tba": en.TBA,
        "fac_daily": {n: [_num(fac.get((n, d), 0)) for d in dates] for n in fac_names},
        "college": _college_payload(snap, en.snapshot(hist, prev) if prev else None, usec, prev_u, daily, dates),
    }
    share = en.university_share(term, hist)
    if len(share):
        uni = en.load_university(term)
        last = uni[uni["date"] == uni["date"].max()]
        payload["uni"] = {"dates": share["date"].tolist(), "university": [_num(v) for v in share["university"]],
                          "afise": [_num(v) for v in share["afise"]], "share": [_num(v * 100) for v in share["share"]],
                          "subjects": int(last["subject"].nunique()), "sections": int(last["sections"].sum()),
                          "uni_ch": [_num(v) for v in share["uni_ch"]], "afise_ch": [_num(v) for v in share["afise_ch"]],
                          "ch_share": [None if v is None or pd.isna(v) else _num(v * 100) for v in share["ch_share"]],
                          "e_by": {k: [_num(v) for v in share[f"e_{k}"]] for k in config.SUBJECTS if f"e_{k}" in share},
                          "ch_by": {k: [_num(v) for v in share[f"ch_{k}"]] for k in config.SUBJECTS if f"ch_{k}" in share}}
    final = en.finals_path(term)
    if final.exists():
        f = pd.read_csv(final, dtype={"class_nbr": str, "section": str, "catalog": str})
        f["enrolled"] = pd.to_numeric(f["enrolled"], errors="coerce")
        payload["final"] = {"stamp": f["date"].max(),
                            "subj": {s: _num(v) for s, v in f.groupby("subject")["enrolled"].sum().items()},
                            "ch": {s: _num(v) for s, v in en.credit_hours(f).items()}}
    return payload


def _check_script(page: str) -> None:
    """Refuse to write the page if its script doesn't parse (one stray quote blanks the whole dashboard).
    Uses node when it is installed; GitHub's runners have it."""
    import os, re, shutil, subprocess, tempfile
    node = shutil.which("node")
    if not node:
        return
    for js in re.findall(r"<script>(.*?)</script>", page, re.S):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(js)
        r = subprocess.run([node, "--check", f.name], capture_output=True, text=True)
        os.unlink(f.name)
        if r.returncode:
            raise SystemExit("The page's script does not parse, so the page was not written:\n" + r.stderr[-1500:])


def build() -> str:
    terms = en.load_terms()
    payload_terms = []
    for term in sorted(terms, key=en.term_key, reverse=True):
        if terms[term].get("last_snapshot"):
            p = term_payload(term, terms[term])
            if p:
                payload_terms.append(p)
    last_run = json.loads(config.LAST_RUN_FILE.read_text()) if config.LAST_RUN_FILE.exists() else {}
    data = {
        "generated": datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d %H:%M"),
        "subjects": config.SUBJECTS, "extra": config.EXTRA_SUBJECTS,
        "college_names": {**config.SUBJECTS, **config.COLLEGE_EXTRA_SUBJECTS}, "colleges": {k: list(v) for k, v in config.COLLEGES.items()},
        "departments": {k: {"full_name": v["full_name"], "college": v.get("college", ""), "subjects": list(v["subjects"].keys()),
                            "separate": {gk: list(gv.keys()) for gk, gv in v.get("separate_groups", {}).items()}}
                        for k, v in getattr(config, "DEPARTMENTS", {}).items()},
        "faculty": config.FACULTY_NAME, "faculty_match": config.FACULTY_MATCH,
        "newest": en.default_term(terms),
        "waiting": sorted([t for t, i in terms.items() if en.tracked(t) and not i.get("available")], key=en.term_key),
        "terms_meta": {t: {k: _clean(v) for k, v in i.items()} for t, i in terms.items()},
        "terms": payload_terms, "last_run": last_run,
        "app_url_chat": config.APP_URL, "chat_url": getattr(config, "CHAT_URL", ""), "system": __import__("assistant").SYSTEM, "levels": en.LEVELS, "blocks": en.TIME_BLOCKS, "weekdays": en.WEEKDAYS,
        "hours": en.HOURS, "hour_labels": [en.hour_label(h) for h in en.HOURS],
    }
    template = (d3charts._TEMPLATE
                .replace("<html><head><meta charset=\"utf-8\">", '<html style="color-scheme:dark"><head><meta charset="utf-8"><meta name="color-scheme" content="dark">')
                .replace("html, body { margin: 0; padding: 0; background: __BG__;", "html, body { margin: 0; padding: 0; background: transparent !important; color-scheme: dark;")
                .replace("__THEME__", json.dumps({**d3charts.THEME, "bg": "#111726", "grid": "rgba(255,255,255,0.09)", "axis": "rgba(255,255,255,0.24)", "neutral": "rgba(255,255,255,0.12)"}))
                .replace("__D3_URLS__", json.dumps(d3charts.D3_URLS))
                .replace("__D3_INLINE__", (d3charts._inline_d3() or "").replace("</script", "<\\/script"))
                .replace("__BG__", "transparent").replace("__TEXT__", d3charts.THEME["text"])
                .replace("background: #262626; border: 1px solid #525252;", "background: rgba(16,22,36,0.92); border: 1px solid rgba(255,255,255,0.18); backdrop-filter: blur(12px);"))
    # The same chart code on a white background, for the page's light theme
    light = {**d3charts.THEME, "bg": "#ffffff", "text": "#161616", "muted": "#525252", "grid": "#e0e0e0",
             "axis": "#8d8d8d", "neutral": "#e0e0e0"}
    template_light = (d3charts._TEMPLATE
                      .replace("<html><head><meta charset=\"utf-8\">", '<html style="color-scheme:light"><head><meta charset="utf-8"><meta name="color-scheme" content="light">')
                      .replace("html, body { margin: 0; padding: 0; background: __BG__;", "html, body { margin: 0; padding: 0; background: transparent !important; color-scheme: light;")
                      .replace("__THEME__", json.dumps(light))
                      .replace("__D3_URLS__", json.dumps(d3charts.D3_URLS))
                      .replace("__D3_INLINE__", (d3charts._inline_d3() or "").replace("</script", "<\\/script"))
                      .replace("__BG__", light["bg"]).replace("__TEXT__", light["text"])
                      .replace("background: #262626; border: 1px solid #525252;", "background: #ffffff; border: 1px solid #c6c6c6;")
                      .replace("#tip .k { color: #A8A8A8; }", "#tip .k { color: #525252; }")
                      .replace("box-shadow: 0 2px 8px rgba(0,0,0,.5);", "box-shadow: 0 2px 8px rgba(0,0,0,.15);")
                      .replace(".err { color: #A8A8A8;", ".err { color: #525252;"))
    page = (PAGE.replace("__DATA__", json.dumps(data, separators=(",", ":")).replace("</", "<\\/"))
            .replace("__TEMPLATE_LIGHT__", json.dumps(template_light).replace("</", "<\\/"))
            .replace("__TEMPLATE__", json.dumps(template).replace("</", "<\\/"))
            .replace("__COLORS__", json.dumps({"blue": d3charts.BLUE, "magenta": d3charts.MAGENTA,
                                               "gold": d3charts.GOLD, "purple": d3charts.PURPLE,
                                               "orange": d3charts.ORANGE})))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    _check_script(page)                           # never replace a working page with a broken one
    OUT.write_text(page)
    return str(OUT)


PAGE = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Enrollment</title>
<script>try { var _t = localStorage.getItem("theme"); document.documentElement.dataset.theme = ["liquid","liquid-tinted","glass","charcoal","random","frost","dark","light"].indexOf(_t) >= 0 ? _t : "random"; } catch (e) { document.documentElement.dataset.theme = "random"; }</script>
<style>
  :root {
    --bg: #070a12;
    --surface: rgba(20, 26, 40, 0.56);
    --surface-2: rgba(28, 36, 54, 0.48);
    --surface-hover: rgba(44, 56, 84, 0.54);
    --sidebar-bg: rgba(11, 15, 25, 0.62);
    --topbar-bg: rgba(10, 14, 24, 0.58);
    --glass-blur: blur(20px) saturate(160%);
    --glass-edge: inset 0 1px 0 rgba(255, 255, 255, 0.08);
    --modal-bg: rgba(14, 19, 32, 0.78);
    --backdrop-bg: rgba(3, 6, 12, 0.58);
    --line: rgba(255, 255, 255, 0.11);
    --line-strong: rgba(255, 255, 255, 0.18);
    --text: #f3f5f8;
    --muted: #9aa3b2;
    --faint: #6f7889;
    --blue: #648fff;
    --blue-soft: rgba(100, 143, 255, 0.14);
    --blue-text: #9db7ff;
    --gold: #eab308;
    --gold-soft: rgba(234, 179, 8, 0.14);
    --gold-text: #facc15;
    --purple: #8b5cf6;
    --purple-soft: rgba(139, 92, 246, 0.16);
    --purple-text: #c4b5fd;
    --green: #22c55e;
    --green-soft: rgba(34, 197, 94, 0.14);
    --green-text: #4ade80;
    --red: #f43f5e;
    --red-soft: rgba(244, 63, 94, 0.14);
    --red-text: #fb7185;
    --amber: #f59e0b;
    --amber-soft: rgba(245, 158, 11, 0.14);
    --amber-text: #fbbf24;
    --orange: #f97316;
    --radius: 12px;
    --radius-sm: 8px;
    --radius-pill: 999px;
    --shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.25);
    --shadow-md: 0 8px 24px rgba(0, 0, 0, 0.35);
    --shadow-lg: 0 20px 56px rgba(0, 0, 0, 0.55);
    --sidebar-w: 262px;
    --topbar-h: 58px;
    --font: "Inter", "Source Sans 3", "Source Sans Pro", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    color-scheme: dark;
  }
  html[data-theme="charcoal"] {
    --bg: #0c0c0d;
    --surface: rgba(24, 24, 26, 0.54);
    --surface-2: rgba(36, 36, 39, 0.46);
    --surface-hover: rgba(54, 54, 58, 0.52);
    --sidebar-bg: rgba(16, 16, 18, 0.58);
    --topbar-bg: rgba(15, 15, 17, 0.56);
    --glass-blur: blur(26px) saturate(118%);
    --glass-edge: inset 0 1px 0 rgba(255, 255, 255, 0.10), inset 0 -1px 0 rgba(255, 255, 255, 0.02);
    --modal-bg: rgba(20, 20, 22, 0.72);
    --backdrop-bg: rgba(0, 0, 0, 0.58);
    --line: rgba(255, 255, 255, 0.11);
    --line-strong: rgba(255, 255, 255, 0.18);
    --text: #f3f3f3;
    --muted: #a3a3a3;
    --faint: #737373;
    --blue: #5b8def;
    --blue-soft: rgba(91, 141, 239, 0.15);
    --blue-text: #a6c4ff;
    --gold: #d4a72c;
    --gold-soft: rgba(212, 167, 44, 0.15);
    --gold-text: #f0c954;
    --green: #4ade80;
    --green-soft: rgba(34, 94, 20, 0.55);
    --green-text: #86efac;
    color-scheme: dark;
  }
  html[data-theme="random"] {
    --bg: #121215;
    --surface: rgba(36, 36, 40, 0.54);
    --surface-2: rgba(50, 50, 56, 0.44);
    --surface-hover: rgba(72, 72, 80, 0.48);
    --sidebar-bg: rgba(28, 28, 32, 0.62);
    --topbar-bg: rgba(28, 28, 32, 0.58);
    --glass-blur: blur(30px) saturate(190%);
    --glass-edge: inset 0 1px 0 rgba(255, 255, 255, 0.15), inset 0 0 0 0.5px rgba(255, 255, 255, 0.06);
    --modal-bg: rgba(30, 30, 34, 0.74);
    --backdrop-bg: rgba(0, 0, 0, 0.52);
    --line: rgba(255, 255, 255, 0.13);
    --line-strong: rgba(255, 255, 255, 0.22);
    --text: #f5f5f7;
    --muted: #aeaeb2;
    --faint: #8e8e93;
    --blue: #0a84ff;
    --blue-soft: rgba(10, 132, 255, 0.20);
    --blue-text: #64d2ff;
    --gold: #ffd60a;
    --gold-soft: rgba(255, 214, 10, 0.16);
    --gold-text: #ffd60a;
    --purple: #bf5af2;
    --purple-soft: rgba(191, 90, 242, 0.18);
    --purple-text: #da8fff;
    --green: #30d158;
    --green-soft: rgba(48, 209, 88, 0.18);
    --green-text: #30d158;
    --red: #ff453a;
    --red-soft: rgba(255, 69, 58, 0.18);
    --red-text: #ff6961;
    --amber: #ff9f0a;
    --amber-soft: rgba(255, 159, 10, 0.18);
    --amber-text: #ffb340;
    --radius: 14px;
    --radius-sm: 9px;
    --font: -apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Segoe UI", Roboto, sans-serif;
    color-scheme: dark;
  }
  html[data-theme="dark"] {
    --bg: #121418;
    --surface: #1a1d24;
    --surface-2: #22262f;
    --surface-hover: #2a2f3a;
    --sidebar-bg: #15181e;
    --topbar-bg: rgba(18, 20, 24, 0.94);
    --glass-blur: none;
    --glass-edge: none;
    --modal-bg: #1a1d24;
    --backdrop-bg: rgba(0, 0, 0, 0.62);
    --line: rgba(255, 255, 255, 0.09);
    --line-strong: rgba(255, 255, 255, 0.16);
    --text: #f3f4f6;
    --muted: #9ca3af;
    --faint: #6b7280;
    color-scheme: dark;
  }
  html[data-theme="liquid-tinted"] {
    --bg: #070a14;
    --surface: rgba(16, 20, 34, 0.80);
    --surface-2: rgba(22, 28, 46, 0.88);
    --surface-hover: rgba(255, 255, 255, 0.10);
    --sidebar-bg: rgba(12, 16, 28, 0.86);
    --topbar-bg: rgba(12, 16, 28, 0.84);
    --glass-blur: blur(34px) saturate(190%);
    --glass-edge: inset 0 1px 0 rgba(255, 255, 255, 0.24), inset 0 -1px 0 rgba(255, 255, 255, 0.05), inset 0 0 0 0.5px rgba(255, 255, 255, 0.14);
    --modal-bg: rgba(14, 18, 32, 0.92);
    --backdrop-bg: rgba(4, 7, 15, 0.62);
    --line: rgba(255, 255, 255, 0.16);
    --line-strong: rgba(255, 255, 255, 0.28);
    --text: #ffffff;
    --muted: #cdd7ea;
    --faint: #9aa8c4;
    --blue: #38bdf8;
    --blue-soft: rgba(56, 189, 248, 0.20);
    --blue-text: #7dd3fc;
    --shadow-sm: 0 4px 16px rgba(0, 0, 0, 0.34), inset 0 1px 0 rgba(255, 255, 255, 0.18);
    --shadow-md: 0 12px 32px rgba(0, 0, 0, 0.44), inset 0 1px 0 rgba(255, 255, 255, 0.22);
    --shadow-lg: 0 28px 72px rgba(0, 0, 0, 0.60), inset 0 1px 0 rgba(255, 255, 255, 0.24);
    color-scheme: dark;
  }
  html[data-theme="liquid-tinted"] body {
    background-color: #070a14;
    background-image:
      radial-gradient(ellipse 72% 54% at 10% 6%, rgba(56, 189, 248, 0.20), transparent 58%),
      radial-gradient(ellipse 68% 52% at 88% 10%, rgba(168, 85, 247, 0.18), transparent 58%),
      radial-gradient(ellipse 64% 48% at 72% 88%, rgba(250, 204, 21, 0.10), transparent 58%),
      radial-gradient(ellipse 58% 46% at 18% 84%, rgba(52, 211, 153, 0.12), transparent 56%);
    background-attachment: fixed;
  }
  html[data-theme="liquid-tinted"] .card,
  html[data-theme="liquid-tinted"] .kpi,
  html[data-theme="liquid-tinted"] .panel,
  html[data-theme="liquid-tinted"] .sidebar,
  html[data-theme="liquid-tinted"] .topbar,
  html[data-theme="liquid-tinted"] .table-wrap,
  html[data-theme="liquid-tinted"] .home-hero {
    backdrop-filter: blur(34px) saturate(190%);
    -webkit-backdrop-filter: blur(34px) saturate(190%);
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.22), inset 0 0 0 0.5px rgba(255, 255, 255, 0.12), 0 12px 32px rgba(0, 0, 0, 0.36);
    border-color: rgba(255, 255, 255, 0.18);
  }
  html[data-theme="liquid"] {
    --bg: #070a14;
    --surface: rgba(20, 26, 42, 0.34);
    --surface-2: rgba(28, 36, 56, 0.44);
    --surface-hover: rgba(255, 255, 255, 0.11);
    --sidebar-bg: rgba(14, 18, 30, 0.36);
    --topbar-bg: rgba(14, 18, 30, 0.34);
    --glass-blur: blur(36px) saturate(210%);
    --glass-edge: inset 0 1px 0 rgba(255, 255, 255, 0.30), inset 0 -1px 0 rgba(255, 255, 255, 0.06), inset 0 0 0 0.5px rgba(255, 255, 255, 0.16);
    --modal-bg: rgba(16, 22, 36, 0.72);
    --backdrop-bg: rgba(4, 7, 15, 0.54);
    --line: rgba(255, 255, 255, 0.14);
    --line-strong: rgba(255, 255, 255, 0.26);
    --text: #f6f8ff;
    --muted: #bec9e0;
    --faint: #8e9cb8;
    --blue: #38bdf8;
    --blue-soft: rgba(56, 189, 248, 0.18);
    --blue-text: #7dd3fc;
    --shadow-sm: 0 4px 16px rgba(0, 0, 0, 0.28), inset 0 1px 0 rgba(255, 255, 255, 0.22);
    --shadow-md: 0 12px 32px rgba(0, 0, 0, 0.38), inset 0 1px 0 rgba(255, 255, 255, 0.26);
    --shadow-lg: 0 28px 72px rgba(0, 0, 0, 0.56), inset 0 1px 0 rgba(255, 255, 255, 0.30);
    color-scheme: dark;
  }
  html[data-theme="frost"] {
    --bg: #eef2f8;
    --surface: rgba(255, 255, 255, 0.62);
    --surface-2: rgba(255, 255, 255, 0.48);
    --surface-hover: rgba(255, 255, 255, 0.80);
    --sidebar-bg: rgba(248, 250, 254, 0.64);
    --topbar-bg: rgba(248, 250, 254, 0.60);
    --glass-blur: blur(30px) saturate(195%);
    --glass-edge: inset 0 1px 0 rgba(255, 255, 255, 0.85), inset 0 0 0 0.5px rgba(255, 255, 255, 0.55);
    --modal-bg: rgba(250, 252, 255, 0.80);
    --backdrop-bg: rgba(15, 23, 42, 0.28);
    --line: rgba(15, 23, 42, 0.08);
    --line-strong: rgba(15, 23, 42, 0.14);
    --text: #1d1d1f;
    --muted: #58585e;
    --faint: #86868b;
    --blue: #007aff;
    --blue-soft: rgba(0, 122, 255, 0.12);
    --blue-text: #0062cc;
    --gold: #c68600;
    --gold-soft: rgba(255, 196, 0, 0.18);
    --gold-text: #8f5c00;
    --purple: #8944ab;
    --purple-soft: rgba(175, 82, 222, 0.13);
    --purple-text: #723094;
    --green: #28cd41;
    --green-soft: rgba(52, 199, 89, 0.16);
    --green-text: #147a2e;
    --red: #ff3b30;
    --red-soft: rgba(255, 59, 48, 0.12);
    --red-text: #c2271e;
    --amber: #ff9500;
    --amber-soft: rgba(255, 149, 0, 0.14);
    --amber-text: #9e5a00;
    --radius: 16px;
    --radius-sm: 10px;
    --shadow-sm: 0 2px 10px rgba(15, 23, 42, 0.05);
    --shadow-md: 0 10px 28px rgba(15, 23, 42, 0.10);
    --shadow-lg: 0 24px 60px rgba(15, 23, 42, 0.18);
    --font: -apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Segoe UI", Roboto, sans-serif;
    color-scheme: light;
  }
  html[data-theme="light"] {
    --bg: #f4f6fa;
    --surface: #ffffff;
    --surface-2: #f8fafc;
    --surface-hover: #eef2f7;
    --sidebar-bg: #ffffff;
    --topbar-bg: rgba(244, 246, 250, 0.88);
    --glass-blur: none;
    --glass-edge: none;
    --modal-bg: #ffffff;
    --backdrop-bg: rgba(15, 23, 42, 0.34);
    --line: rgba(15, 23, 42, 0.09);
    --line-strong: rgba(15, 23, 42, 0.18);
    --text: #0f172a;
    --muted: #475569;
    --faint: #64748b;
    --blue: #2563eb;
    --blue-soft: rgba(37, 99, 235, 0.10);
    --blue-text: #1d4ed8;
    --gold: #b45309;
    --gold-soft: rgba(217, 119, 6, 0.11);
    --gold-text: #92400e;
    --purple: #7c3aed;
    --purple-soft: rgba(124, 58, 237, 0.10);
    --purple-text: #6d28d9;
    --green: #16a34a;
    --green-soft: rgba(22, 163, 74, 0.10);
    --green-text: #15803d;
    --red: #dc2626;
    --red-soft: rgba(220, 38, 38, 0.09);
    --red-text: #b91c1c;
    --amber: #d97706;
    --amber-soft: rgba(217, 119, 6, 0.12);
    --amber-text: #b45309;
    --orange: #ea580c;
    --shadow-sm: 0 1px 2px rgba(15, 23, 42, 0.05);
    --shadow-md: 0 6px 20px rgba(15, 23, 42, 0.08);
    --shadow-lg: 0 20px 50px rgba(15, 23, 42, 0.18);
    color-scheme: light;
  }

  *, *::before, *::after { box-sizing: border-box; }
  html { scroll-behavior: smooth; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font: 14.5px/1.55 var(--font);
    -webkit-font-smoothing: antialiased;
    text-rendering: optimizeLegibility;
  }
  html[data-theme="liquid"] body {
    background-color: #070a14;
    background-image:
      radial-gradient(ellipse 72% 54% at 10% 6%, rgba(56, 189, 248, 0.28), transparent 58%),
      radial-gradient(ellipse 68% 52% at 88% 10%, rgba(168, 85, 247, 0.26), transparent 58%),
      radial-gradient(ellipse 64% 48% at 72% 88%, rgba(250, 204, 21, 0.14), transparent 58%),
      radial-gradient(ellipse 58% 46% at 18% 84%, rgba(52, 211, 153, 0.16), transparent 56%);
    background-attachment: fixed;
  }
  html[data-theme="liquid"] .card,
  html[data-theme="liquid"] .kpi,
  html[data-theme="liquid"] .panel,
  html[data-theme="liquid"] .sidebar,
  html[data-theme="liquid"] .topbar,
  html[data-theme="liquid"] .table-wrap,
  html[data-theme="liquid"] .home-hero {
    backdrop-filter: blur(36px) saturate(210%);
    -webkit-backdrop-filter: blur(36px) saturate(210%);
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.28), inset 0 0 0 0.5px rgba(255, 255, 255, 0.14), 0 12px 32px rgba(0, 0, 0, 0.32);
    border-color: rgba(255, 255, 255, 0.16);
  }
  html[data-theme="frost"] body {
    background-color: #edf1f8;
    background-image:
      radial-gradient(ellipse 75% 58% at 12% 10%, rgba(125, 185, 255, 0.34), transparent 62%),
      radial-gradient(ellipse 68% 52% at 88% 12%, rgba(205, 175, 255, 0.30), transparent 60%),
      radial-gradient(ellipse 70% 50% at 74% 88%, rgba(140, 228, 210, 0.28), transparent 60%),
      radial-gradient(ellipse 60% 48% at 18% 85%, rgba(255, 200, 175, 0.24), transparent 60%);
    background-attachment: fixed;
  }
  html[data-theme="glass"] body {
    background-color: #070a12;
    background-image:
      radial-gradient(ellipse 80% 55% at 12% 8%, rgba(56, 110, 245, 0.24), transparent 62%),
      radial-gradient(ellipse 65% 50% at 88% 12%, rgba(139, 92, 246, 0.20), transparent 60%),
      radial-gradient(ellipse 70% 55% at 72% 88%, rgba(234, 179, 8, 0.10), transparent 60%),
      radial-gradient(ellipse 55% 45% at 18% 82%, rgba(20, 184, 166, 0.11), transparent 58%);
    background-attachment: fixed;
  }
  html[data-theme="charcoal"] body {
    background-color: #0c0c0d;
    background-image:
      radial-gradient(ellipse 85% 50% at 18% 6%, rgba(255, 255, 255, 0.095), transparent 60%),
      radial-gradient(ellipse 70% 48% at 88% 18%, rgba(210, 210, 215, 0.07), transparent 60%),
      radial-gradient(ellipse 75% 45% at 62% 96%, rgba(255, 255, 255, 0.06), transparent 62%);
    background-attachment: fixed;
  }
  html[data-theme="random"] body {
    background-color: #141418;
    background-image:
      radial-gradient(ellipse 75% 55% at 14% 10%, rgba(160, 170, 195, 0.22), transparent 60%),
      radial-gradient(ellipse 68% 50% at 85% 12%, rgba(10, 132, 255, 0.20), transparent 58%),
      radial-gradient(ellipse 62% 48% at 74% 88%, rgba(191, 90, 242, 0.14), transparent 60%),
      radial-gradient(ellipse 60% 46% at 22% 84%, rgba(48, 209, 88, 0.10), transparent 58%);
    background-attachment: fixed;
  }
  :focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
  a { color: var(--blue-text); text-decoration: none; }
  a:hover { text-decoration: underline; }
  button, select, input { font: inherit; color: inherit; }
  button {
    background: var(--surface);
    color: var(--text);
    border: 1px solid var(--line-strong);
    border-radius: var(--radius-sm);
    padding: 6px 12px;
    cursor: pointer;
    transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease, transform 0.1s ease;
  }
  button:hover { background: var(--surface-hover); border-color: var(--blue); }
  select, input[type="search"], input[type="text"] {
    background: var(--surface);
    color: var(--text);
    border: 1px solid var(--line-strong);
    border-radius: var(--radius-sm);
    padding: 6px 10px;
    transition: border-color 0.15s ease, box-shadow 0.15s ease;
  }
  select:focus, input[type="search"]:focus, input[type="text"]:focus {
    outline: none;
    border-color: var(--blue);
    box-shadow: 0 0 0 3px var(--blue-soft);
  }
  input[type="search"] { width: min(300px, 100%); }
  .num, td.num, th.num, .kpi .v, .bn, .sh, .tabnum { font-variant-numeric: tabular-nums; }

  /* ===== App Shell ===== */
  .app { display: flex; min-height: 100vh; }

  /* Sidebar */
  .sidebar {
    position: fixed;
    top: 0; left: 0; bottom: 0;
    width: var(--sidebar-w);
    background: var(--sidebar-bg);
    backdrop-filter: var(--glass-blur);
    -webkit-backdrop-filter: var(--glass-blur);
    border-right: 1px solid var(--line);
    display: flex;
    flex-direction: column;
    z-index: 30;
    transition: transform 0.22s cubic-bezier(0.22, 1, 0.36, 1);
  }
  .sb-brand {
    display: flex;
    align-items: center;
    gap: 11px;
    padding: 14px 16px 12px;
    border-bottom: 1px solid var(--line);
    cursor: pointer;
    text-align: left;
    background: transparent;
    border-top: 0; border-left: 0; border-right: 0;
    border-radius: 0;
    width: 100%;
  }
  .sb-brand:hover { background: var(--surface-hover); border-color: var(--line); }
  .sb-logo {
    width: 34px; height: 34px; border-radius: 10px;
    background: linear-gradient(135deg, #2563eb 0%, #648fff 55%, #eab308 100%);
    display: flex; align-items: center; justify-content: center;
    color: #fff; flex: none;
    box-shadow: 0 4px 12px rgba(37, 99, 235, 0.3);
  }
  .sb-logo svg { width: 19px; height: 19px; }
  .sb-bt { min-width: 0; }
  .sb-bt strong { display: block; font-size: 15.5px; font-weight: 700; letter-spacing: -0.015em; line-height: 1.2; }
  .sb-bt span { display: block; font-size: 11.5px; color: var(--muted); line-height: 1.3; }
  .sb-x { display: none; margin-left: auto; border: 0; background: transparent; padding: 4px 6px; font-size: 16px; color: var(--muted); }

  .sb-search-wrap { padding: 10px 12px 6px; }
  .sb-search {
    width: 100%;
    display: flex; align-items: center; gap: 8px;
    padding: 7px 10px;
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: var(--radius-sm);
    color: var(--muted);
    font-size: 13px;
    text-align: left;
  }
  .sb-search:hover { border-color: var(--line-strong); color: var(--text); background: var(--surface-2); }
  .sb-search svg { width: 14px; height: 14px; flex: none; opacity: 0.75; }
  .sb-search .sb-stxt { flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  kbd {
    font: 600 10.5px/1 var(--font);
    padding: 3px 5px;
    border-radius: 5px;
    background: var(--surface-2);
    border: 1px solid var(--line-strong);
    color: var(--muted);
    flex: none;
  }

  .sb-nav {
    flex: 1 1 auto;
    overflow-y: auto;
    padding: 6px 10px 14px;
    scrollbar-width: thin;
    scrollbar-color: var(--line-strong) transparent;
  }
  .sb-nav::-webkit-scrollbar { width: 6px; }
  .sb-nav::-webkit-scrollbar-thumb { background: var(--line-strong); border-radius: 3px; }
  .nav-group { margin-top: 10px; }
  .nav-group:first-child { margin-top: 2px; }
  .nav-gbtn {
    width: 100%;
    display: flex; align-items: center; gap: 6px;
    padding: 5px 8px;
    border: 0;
    background: transparent;
    color: var(--faint);
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    border-radius: 6px;
    text-align: left;
  }
  .nav-gbtn:hover { background: var(--surface-hover); color: var(--text); }
  .nav-gbtn .ng-car { margin-left: auto; transition: transform 0.16s ease; opacity: 0.7; font-size: 10px; }
  .nav-group.closed .nav-gbtn .ng-car { transform: rotate(-90deg); }
  .nav-group.closed .nav-items { display: none; }
  .nav-items { display: flex; flex-direction: column; gap: 1px; margin-top: 2px; }
  .nav-item {
    width: 100%;
    display: flex; align-items: center; gap: 9px;
    padding: 6.5px 10px;
    border: 0;
    border-radius: 8px;
    background: transparent;
    color: var(--muted);
    font-size: 13.5px;
    font-weight: 500;
    text-align: left;
    position: relative;
  }
  .nav-item svg { width: 15px; height: 15px; flex: none; opacity: 0.8; }
  .nav-item:hover { background: var(--surface-hover); color: var(--text); }
  .nav-item.on {
    background: var(--blue-soft);
    color: var(--blue-text);
    font-weight: 600;
  }
  .nav-item.on::before {
    content: "";
    position: absolute;
    left: 0; top: 6px; bottom: 6px;
    width: 3px;
    border-radius: 0 3px 3px 0;
    background: var(--blue);
  }
  .nav-item .ni-lbl { flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .nav-item .ni-tag {
    font-size: 10px; font-weight: 700;
    padding: 1px 6px; border-radius: var(--radius-pill);
    background: var(--purple-soft); color: var(--purple-text);
    letter-spacing: 0.02em;
  }
  .nav-item .ni-cnt {
    font-size: 11px; color: var(--faint); font-variant-numeric: tabular-nums;
  }
  .nav-item.on .ni-cnt { color: var(--blue-text); opacity: 0.85; }
  /* Dynamic scoped navigation (Colleges & Departments show pages ONLY when selected) */
  .sb-scope { display: flex; flex-direction: column; gap: 4px; margin-top: 2px; }
  .sb-back {
    display: inline-flex; align-items: center; gap: 5px;
    border: 0; background: transparent; color: var(--muted);
    font-size: 11.5px; font-weight: 600; padding: 3px 10px;
    border-radius: 6px; text-align: left; width: fit-content;
  }
  .sb-back:hover { color: var(--text); background: var(--surface-hover); }
  .sb-scope-card {
    margin: 2px 2px 4px; padding: 9px 10px;
    border: 1px solid var(--gold); border-radius: var(--radius-sm);
    background: var(--gold-soft);
    display: flex; flex-direction: column; gap: 3px;
  }
  .sb-scope-card.col { border-color: var(--blue); background: var(--blue-soft); }
  .sb-scope-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
  .sb-scope-name { font-size: 12.5px; font-weight: 700; color: var(--text); line-height: 1.25; }
  .sb-scope-sel {
    width: 100%; border: 1px solid var(--line); border-radius: 6px;
    background: var(--surface-2); color: var(--text);
    font-size: 12.5px; font-weight: 700; padding: 4px 6px; cursor: pointer;
  }
  .sb-scope-meta { font-size: 11px; color: var(--muted); font-variant-numeric: tabular-nums; }
  .sb-pick {
    width: 100%; display: flex; align-items: center; gap: 8px;
    padding: 6.5px 10px; border: 1px solid transparent; border-radius: 8px;
    background: transparent; color: var(--text); font-size: 13px; font-weight: 500; text-align: left;
  }
  .sb-pick:hover { background: var(--surface-hover); border-color: var(--line); }
  .sb-pick .sp-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--gold); flex: none; }
  .sb-pick.col .sp-dot { background: var(--blue); }
  .sb-pick .sp-lbl { flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .sb-pick .sp-cnt { font-size: 11px; color: var(--faint); font-variant-numeric: tabular-nums; }
  .sb-pick .sp-arr { font-size: 13px; color: var(--faint); line-height: 1; }
  .dir-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 10px 0 12px; }
  .dir-toolbar .fq { flex: 1; min-width: 220px; max-width: 340px; }
  .dir-pill {
    font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: var(--radius-pill);
    background: var(--blue-soft); color: var(--blue-text); display: inline-block; width: fit-content;
  }

  .sb-foot {
    border-top: 1px solid var(--line);
    padding: 10px 12px 12px;
    display: flex; flex-direction: column; gap: 8px;
    background: var(--sidebar-bg);
  }
  .live {
    margin: 0;
    font-size: 11.5px;
    line-height: 1.35;
    color: var(--muted);
    display: flex; align-items: flex-start; gap: 7px;
  }
  .live::before {
    content: "";
    width: 8px; height: 8px; border-radius: 50%;
    background: var(--faint);
    margin-top: 4px; flex: none;
  }
  .live.on::before { background: var(--green); box-shadow: 0 0 0 3px var(--green-soft); }
  .live.off::before { background: var(--amber); }
  .sb-foot-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  .sb-theme-top { padding: 10px 12px 2px; }
  .sb-theme-top .sb-tl { display: block; font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.06em; color: var(--faint); margin: 0 0 5px 2px; }
  .themesw {
    display: flex;
    flex-wrap: wrap;
    gap: 3px;
    width: 100%;
    border: 1px solid var(--line-strong);
    border-radius: 10px;
    padding: 3px;
    background: var(--surface);
  }
  .themesw button {
    flex: 1 1 auto;
    border: 0; background: transparent; color: var(--muted);
    border-radius: 7px;
    padding: 4px 7px; font-size: 11.5px; font-weight: 500;
    text-align: center;
    white-space: nowrap;
  }
  .themesw button:hover { color: var(--text); background: var(--surface-hover); }
  .themesw button.on { background: var(--blue); color: #fff; font-weight: 600; }
  .theme-select {
    background: var(--surface); color: var(--text);
    border: 1px solid var(--line-strong);
    border-radius: var(--radius-pill);
    padding: 5px 10px; font-size: 12.5px; font-weight: 600;
    cursor: pointer;
  }
  @media (max-width: 1024px) { .theme-select { display: none; } }

  .sb-backdrop {
    display: none;
    position: fixed; inset: 0;
    background: rgba(0, 0, 0, 0.55);
    z-index: 25;
    backdrop-filter: blur(2px);
  }
  body.nav-open .sb-backdrop { display: block; }

  /* Main area */
  .main-col {
    flex: 1 1 auto;
    min-width: 0;
    margin-left: var(--sidebar-w);
    display: flex;
    flex-direction: column;
    min-height: 100vh;
  }

  /* Topbar */
  .topbar {
    position: sticky;
    top: 0;
    height: var(--topbar-h);
    background: var(--topbar-bg);
    backdrop-filter: blur(22px) saturate(165%);
    -webkit-backdrop-filter: blur(22px) saturate(165%);
    border-bottom: 1px solid var(--line);
    box-shadow: var(--glass-edge);
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 0 24px;
    z-index: 15;
  }
  /* Reserve space on wide screens so the external Operational health badge never overlaps buttons */
  @media (min-width: 901px) { .topbar { padding-right: 138px; } }
  .menu-btn {
    display: none;
    border: 1px solid var(--line-strong);
    background: var(--surface);
    border-radius: var(--radius-sm);
    width: 34px; height: 34px;
    padding: 0;
    align-items: center; justify-content: center;
    flex: none;
  }
  .menu-btn svg { width: 18px; height: 18px; }
  .breadcrumb {
    display: flex; align-items: center; gap: 6px;
    min-width: 0; flex: 0 1 auto;
    font-size: 13.5px; color: var(--muted);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .breadcrumb a { color: var(--muted); cursor: pointer; font-weight: 500; }
  .breadcrumb a:hover { color: var(--text); text-decoration: none; }
  .breadcrumb .sep { opacity: 0.45; }
  .breadcrumb b { color: var(--text); font-weight: 600; overflow: hidden; text-overflow: ellipsis; }
  .top-live {
    display: inline-flex; align-items: center; gap: 6px;
    padding: 3px 10px; border-radius: var(--radius-pill);
    background: var(--surface); border: 1px solid var(--line);
    font-size: 11.5px; font-weight: 600; color: var(--muted);
    white-space: nowrap; flex: none; margin: 0 auto 0 6px;
  }
  .top-live::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: var(--faint); flex: none; }
  .top-live.on { color: var(--green-text); border-color: rgba(34, 197, 94, 0.30); background: var(--green-soft); }
  .top-live.on::before { background: var(--green); box-shadow: 0 0 0 3px rgba(34, 197, 94, 0.22); }
  .top-live.off::before { background: var(--amber); }
  @media (max-width: 820px) { .top-live { display: none; } .breadcrumb { flex: 1 1 auto; } }
  .top-right { display: flex; align-items: center; gap: 8px; flex: none; }
  .term-pick { display: flex; align-items: center; gap: 6px; }
  .term-pick label { font-size: 12px; color: var(--muted); font-weight: 600; display: none; }
  @media (min-width: 680px) { .term-pick label { display: inline; } }
  .term-pick select { padding: 5px 10px; font-size: 13px; font-weight: 600; border-radius: var(--radius-pill); background: var(--surface); }
  .icon-btn {
    padding: 5px 10px; border-radius: var(--radius-pill); font-size: 12.5px; font-weight: 600;
    display: inline-flex; align-items: center; gap: 5px; white-space: nowrap;
  }
  .ask-ctx {
    background: var(--blue-soft);
    border: 1px solid rgba(100, 143, 255, 0.35);
    color: var(--blue-text);
    border-radius: var(--radius-pill);
    padding: 5px 11px;
    font-size: 12.5px;
    font-weight: 600;
    white-space: nowrap;
    display: inline-flex; align-items: center; gap: 5px;
  }
  .ask-ctx:hover { background: var(--blue); border-color: var(--blue); color: #fff; }
  .top-cmdk { display: none; }
  @media (max-width: 1024px) { .top-cmdk { display: inline-flex; } }

  /* Content */
  .content {
    width: 100%;
    max-width: 1320px;
    margin: 0 auto;
    padding: 16px 24px 80px;
    flex: 1 1 auto;
  }

  /* Page header */
  .page-head {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: flex-end;
    gap: 8px 18px;
    margin-bottom: 12px;
  }
  .page-head-main { min-width: 0; flex: 1 1 320px; }
  .eyebrow {
    display: inline-flex; align-items: center; gap: 6px;
    font-size: 11.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.06em;
    color: var(--blue-text); margin-bottom: 4px;
  }
  .eyebrow.gold { color: var(--gold-text); }
  .eyebrow.purple { color: var(--purple-text); }
  h1 { font-size: clamp(24px, 3vw, 31px); font-weight: 750; letter-spacing: -0.025em; margin: 0 0 4px; line-height: 1.18; }
  .page-sub { margin: 0; color: var(--muted); font-size: 14px; max-width: 72ch; }
  .meta-pills { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .mpill {
    font-size: 12px; color: var(--muted);
    background: var(--surface); border: 1px solid var(--line);
    border-radius: var(--radius-pill); padding: 4px 10px;
    white-space: nowrap;
  }
  .mpill b { color: var(--text); font-weight: 600; }
  .mpill.wait { border-style: dashed; color: var(--faint); max-width: 340px; overflow: hidden; text-overflow: ellipsis; }

  /* Filter chips bar */
  .filter-bar {
    display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px;
    padding: 10px 14px;
    margin-bottom: 14px;
    background: var(--surface);
    backdrop-filter: var(--glass-blur);
    -webkit-backdrop-filter: var(--glass-blur);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    box-shadow: var(--shadow-sm), var(--glass-edge);
  }
  .filter-bar .sl { font-size: 12px; font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .chip {
    border: 1px solid var(--line-strong);
    background: var(--surface-2);
    color: var(--muted);
    border-radius: var(--radius-pill);
    padding: 4px 11px;
    cursor: pointer; user-select: none;
    font-size: 12.5px; font-weight: 600;
    transition: all 0.14s ease;
  }
  .chip:hover { color: var(--text); border-color: var(--blue); }
  .chip.on { background: var(--blue); border-color: var(--blue); color: #fff; }
  .chip.gold.on { background: #b45309; border-color: #eab308; color: #fff; }
  html[data-theme="dark"] .chip.gold.on { background: var(--gold); border-color: var(--gold); color: #11141b; }
  .chip-reset {
    border: 0; background: transparent; color: var(--blue-text);
    font-size: 12px; font-weight: 600; padding: 3px 6px; margin-left: auto;
  }
  .chip-reset:hover { background: var(--blue-soft); border-color: transparent; }

  /* KPI Grid */
  .kpis {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 12px;
    margin: 0 0 16px;
  }
  .kpis.k3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .kpis.k2 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .kpis.ph-compact { grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 8px; margin-bottom: 12px; }
  .kpis.ph-compact .kpi { padding: 10px 12px; }
  .kpis.ph-compact .kpi .v { font-size: 20px; }
  @media (max-width: 1120px) { .kpis.ph-compact { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
  @media (max-width: 560px) { .kpis.ph-compact { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  @media (max-width: 1120px) { .kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  @media (max-width: 560px) { .kpis, .kpis.k3, .kpis.k2 { grid-template-columns: 1fr; } }
  .kpi {
    background: var(--surface);
    backdrop-filter: var(--glass-blur);
    -webkit-backdrop-filter: var(--glass-blur);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 14px 16px;
    box-shadow: var(--shadow-sm), var(--glass-edge);
    position: relative;
    overflow: hidden;
    display: flex; flex-direction: column; gap: 3px;
  }
  .kpi::before {
    content: "";
    position: absolute; top: 0; left: 0; right: 0; height: 3px;
    background: var(--blue); opacity: 0.55;
  }
  .kpi.hl::before { background: var(--gold); opacity: 0.95; }
  .kpi.ph::before { background: var(--purple); opacity: 0.95; }
  .kpi .l {
    font-size: 12px; font-weight: 600; color: var(--muted);
    letter-spacing: 0.01em;
  }
  .kpi .v {
    font-size: 29px; font-weight: 750; letter-spacing: -0.025em;
    line-height: 1.15; color: var(--text);
  }
  .kpi.hl .v { color: var(--gold-text); }

  /* Compact KPI mode for sub-pages (Overview & Home keep full 4-card KPI grid) */
  #kpiSlot { position: relative; }
  #kpiSlot.compact .kpis {
    display: flex; flex-wrap: wrap; align-items: center; gap: 6px;
    margin: 0 0 8px; padding-right: 90px;
  }
  #kpiSlot.compact .kpi {
    display: inline-flex; flex-direction: row; align-items: baseline; gap: 6px;
    padding: 4px 10px; border-radius: 8px;
    box-shadow: none; flex: 0 0 auto; min-width: 0;
  }
  #kpiSlot.compact .kpi::before { display: none; }
  #kpiSlot.compact .kpi .l { font-size: 10.5px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); white-space: nowrap; margin: 0; }
  #kpiSlot.compact .kpi .v { font-size: 13.5px; font-weight: 700; margin: 0; line-height: 1.2; white-space: nowrap; }
  #kpiSlot.compact .kpi > :not(.l):not(.v) { display: none !important; }
  .kpi-toggle {
    position: absolute; top: 2px; right: 0;
    border: 1px solid var(--line-strong); background: var(--surface-2); color: var(--muted);
    border-radius: var(--radius-pill); padding: 4px 10px;
    font-size: 11.5px; font-weight: 600; cursor: pointer;
    transition: all 0.14s ease; white-space: nowrap;
  }
  .kpi-toggle:hover { color: var(--text); border-color: var(--blue); background: var(--surface-hover); }
  #kpiSlot:not(.compact) .kpi-toggle { position: static; margin: -8px 0 10px auto; display: inline-flex; }
  #kpiSlot.compact-wrap { display: flex; flex-direction: column; }
  .sub-compact .filter-bar {
    flex-wrap: nowrap; align-items: center; gap: 6px 8px;
    padding: 5px 10px; margin-bottom: 6px; overflow-x: auto;
  }
  .sub-compact .filter-bar .sl { font-size: 10.5px; white-space: nowrap; flex: none; }
  .sub-compact .filter-bar .chips { flex-wrap: nowrap; gap: 4px; }
  .sub-compact .filter-bar .chip { padding: 2px 8px; font-size: 11.5px; white-space: nowrap; }
  .sub-compact .filter-bar .chip-reset { font-size: 11.5px; white-space: nowrap; flex: none; margin-left: auto; }
  .sub-compact .page-head { margin-bottom: 8px; }
  .sub-compact .page-sub { display: none; }
  @media (max-width: 720px) {
    .sub-compact .filter-bar { flex-wrap: wrap; }
    .sub-compact .filter-bar .chips { flex-wrap: wrap; }
    #kpiSlot.compact .kpis { padding-right: 0; }
    .kpi-toggle { position: static; align-self: flex-start; margin: 0 0 8px; }
  }
  .kpi.ph .v { color: var(--purple-text); }
  .kpi .d { font-size: 12.5px; color: var(--muted); line-height: 1.4; }
  .kpi .vs {
    display: inline-flex; align-items: center; gap: 4px;
    width: fit-content; max-width: 100%;
    font-size: 11.5px; font-weight: 700;
    padding: 2px 8px; border-radius: var(--radius-pill);
    margin-top: 3px;
  }
  .vs.up { background: var(--green-soft); color: var(--green-text); }
  .vs.down { background: var(--red-soft); color: var(--red-text); }
  .vs.same { background: var(--amber-soft); color: var(--amber-text); }
  span.chg .vs { display: inline-flex; padding: 1px 6px; border-radius: var(--radius-pill); font-size: 11.5px; font-weight: 700; }

  /* Insight / Callout */
  .insight {
    background: linear-gradient(135deg, var(--blue-soft), rgba(100, 143, 255, 0.04));
    border: 1px solid rgba(100, 143, 255, 0.25);
    border-left: 4px solid var(--blue);
    padding: 13px 16px;
    border-radius: var(--radius);
    color: var(--text);
    font-size: 14px;
    line-height: 1.6;
    margin: 0 0 16px;
  }
  .insight.gold {
    background: linear-gradient(135deg, var(--gold-soft), rgba(234, 179, 8, 0.03));
    border-color: rgba(234, 179, 8, 0.30);
    border-left-color: var(--gold);
  }
  .insight.sum { margin-top: 10px; }

  .note {
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 12px 16px;
    color: var(--muted);
    margin: 12px 0;
    font-size: 13.5px;
    line-height: 1.55;
  }
  .warn { background: var(--amber-soft); border-color: rgba(245, 158, 11, 0.35); color: var(--text); }
  .ok { background: var(--green-soft); border-color: rgba(34, 197, 94, 0.35); color: var(--text); }
  .warn-red { background: var(--red-soft); border: 1px solid rgba(244, 63, 94, 0.45); color: var(--text); border-radius: var(--radius); padding: 11px 14px; margin: 10px 0; font-size: 13.5px; }
  .empty-state {
    background: var(--surface);
    border: 1px dashed var(--line-strong);
    border-radius: var(--radius);
    padding: 28px 20px;
    text-align: center;
    margin: 14px 0;
  }
  .empty-state b { display: block; font-size: 15.5px; margin-bottom: 4px; color: var(--text); }
  .empty-state p { margin: 0 auto 14px; color: var(--muted); max-width: 56ch; font-size: 13.5px; }
  .empty-actions { display: flex; flex-wrap: wrap; gap: 8px; justify-content: center; }

  /* Section jump bar */
  #jumpBarSlot {
    position: sticky;
    top: var(--topbar-h);
    z-index: 12;
    margin: 0 0 16px;
  }
  #jumpBarSlot:empty { display: none; margin: 0; }
  .jump-bar {
    display: flex; align-items: center; gap: 6px;
    overflow-x: auto;
    padding: 8px 10px;
    background: var(--topbar-bg);
    backdrop-filter: blur(20px) saturate(160%);
    -webkit-backdrop-filter: blur(20px) saturate(160%);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    box-shadow: var(--shadow-sm), var(--glass-edge);
    scrollbar-width: none;
  }
  .jump-bar::-webkit-scrollbar { display: none; }
  .jump-lbl { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; color: var(--faint); margin-right: 4px; flex: none; }
  .jump-pill {
    flex: none;
    max-width: 220px;
    overflow: hidden;
    text-overflow: ellipsis;
    font-size: 12.5px; font-weight: 500;
    color: var(--muted);
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: var(--radius-pill);
    padding: 4px 10px;
    white-space: nowrap;
  }
  .jump-pill:hover { color: var(--blue-text); border-color: var(--blue); background: var(--blue-soft); text-decoration: none; }

  /* Headings & prose */
  h2 { font-size: 19px; font-weight: 700; letter-spacing: -0.015em; margin: 26px 0 6px; line-height: 1.3; scroll-margin-top: 126px; }
  .pane > h2:first-child, .mpane > h2:first-child { margin-top: 8px; }
  h3 { font-size: 15.5px; font-weight: 650; margin: 18px 0 6px; line-height: 1.3; }
  .sub, .cap { color: var(--muted); font-size: 13.5px; line-height: 1.5; }
  .cap { margin: 0 0 10px; max-width: 82ch; }
  .muted { color: var(--muted); font-size: 12.5px; }

  /* Sub-tabs (segmented pill bar) */
  .tab-head-row {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 12px;
    margin: 2px 0 12px;
  }
  .tab-head-row .mtabs { margin: 0; }
  .view-toggle {
    font-size: 12px; font-weight: 600; color: var(--muted);
    background: var(--surface); border: 1px solid var(--line);
    border-radius: var(--radius-pill); padding: 5px 11px;
    white-space: nowrap;
  }
  .view-toggle:hover { color: var(--text); border-color: var(--blue); }
  .tsec-pane { display: none; }
  .tsec-pane.on { display: block; animation: fadeIn 0.16s ease; }
  .pane.show-all .tsec-pane { display: block; margin-top: 12px; padding-top: 8px; border-top: 1px solid var(--line); }
  .pane.show-all .tsec-pane:first-of-type { border-top: 0; padding-top: 0; }
  .pane.show-all .tsec-pane::before {
    content: attr(data-tlabel);
    display: inline-block; font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.06em;
    color: var(--blue-text); background: var(--blue-soft); border-radius: var(--radius-pill);
    padding: 2px 8px; margin-bottom: 4px;
  }
  .mtabs {
    display: flex; flex-wrap: wrap; gap: 4px;
    padding: 4px;
    background: var(--surface);
    backdrop-filter: var(--glass-blur);
    -webkit-backdrop-filter: var(--glass-blur);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    box-shadow: var(--shadow-sm), var(--glass-edge);
    width: fit-content; max-width: 100%;
    margin: 4px 0 12px;
  }
  .mtabs .tab {
    padding: 6px 13px;
    border-radius: 8px;
    cursor: pointer;
    color: var(--muted);
    font-size: 13px; font-weight: 600;
    border: 0;
    background: transparent;
    transition: all 0.14s ease;
    white-space: nowrap;
  }
  .mtabs .tab:hover { color: var(--text); background: var(--surface-hover); }
  .mtabs .tab.on { background: var(--blue); color: #fff; box-shadow: 0 1px 4px rgba(37, 99, 235, 0.35); }
  .mpane { display: none; padding-top: 2px; }
  .mpane.on { display: block; animation: fadeIn 0.16s ease; }
  .pane { display: none; }
  .pane.on { display: block; animation: fadeIn 0.16s ease; }
  @keyframes fadeIn { from { opacity: 0; transform: translateY(3px); } to { opacity: 1; transform: none; } }

  /* Chart cards & 2-col layout */
  .cols { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 18px; margin: 12px 0; }
  .cols > div {
    min-width: 0;
    background: var(--surface);
    backdrop-filter: var(--glass-blur);
    -webkit-backdrop-filter: var(--glass-blur);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 14px 16px;
    box-shadow: var(--shadow-sm), var(--glass-edge);
  }
  .cols > div > h2:first-child, .cols > div > h3:first-child { margin-top: 0; }
  .cols .kpis { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin: 8px 0 10px; }
  .cols .kpi { padding: 10px 12px; background: var(--surface-2); box-shadow: none; }
  .cols .kpi .v { font-size: 21px; }
  @media (max-width: 960px) { .cols { grid-template-columns: 1fr; } }
  @media (max-width: 560px) { .cols .kpis { grid-template-columns: 1fr; } }

  .chart-card {
    background: var(--surface);
    backdrop-filter: var(--glass-blur);
    -webkit-backdrop-filter: var(--glass-blur);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 12px 14px;
    margin: 8px 0 16px;
    box-shadow: var(--shadow-sm), var(--glass-edge);
    overflow: hidden;
  }
  .cols > div .chart-card { background: transparent; border: 0; padding: 0; margin: 6px 0 0; box-shadow: none; }
  iframe.chart { width: 100%; border: 0; display: block; border-radius: 8px; background: transparent; color-scheme: dark; }
  html[data-theme="light"] iframe.chart, html[data-theme="frost"] iframe.chart { color-scheme: light; }

  /* Home / Executive Dashboard */
  .home-hero-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; margin: 16px 0 22px; }
  @media (max-width: 860px) { .home-hero-grid { grid-template-columns: 1fr; } }
  .scope-card {
    background: var(--surface);
    backdrop-filter: var(--glass-blur);
    -webkit-backdrop-filter: var(--glass-blur);
    border: 1px solid var(--line);
    border-radius: 16px;
    padding: 18px 20px;
    box-shadow: var(--shadow-sm), var(--glass-edge);
    display: flex; flex-direction: column; gap: 12px;
    position: relative; overflow: hidden;
  }
  .scope-card::before { content: ""; position: absolute; top: 0; left: 0; right: 0; height: 4px; background: var(--gold); }
  .scope-card.blue::before { background: linear-gradient(90deg, var(--blue), var(--purple)); }
  .sc-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }
  .sc-badge {
    font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.06em;
    padding: 3px 8px; border-radius: var(--radius-pill);
    background: var(--gold-soft); color: var(--gold-text);
  }
  .scope-card.blue .sc-badge { background: var(--blue-soft); color: var(--blue-text); }
  .sc-head h2 { margin: 4px 0 2px; font-size: 20px; }
  .sc-head p { margin: 0; color: var(--muted); font-size: 13px; }
  .sc-nums { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
  .sc-stat .l { font-size: 11.5px; color: var(--muted); }
  .sc-stat .v { font-size: 24px; font-weight: 750; font-variant-numeric: tabular-nums; line-height: 1.2; }
  .sc-stat .d { font-size: 11.5px; color: var(--faint); }
  .sc-fillbar { height: 7px; border-radius: 999px; background: var(--surface-2); overflow: hidden; border: 1px solid var(--line); }
  .sc-fillbar i { display: block; height: 100%; background: linear-gradient(90deg, var(--blue), var(--gold)); border-radius: 999px; }
  .sc-chips { display: flex; flex-wrap: wrap; gap: 5px; }
  .sc-chips span { font-size: 11.5px; font-weight: 600; color: var(--muted); background: var(--surface-2); border: 1px solid var(--line); border-radius: var(--radius-pill); padding: 2px 8px; }
  .sc-actions { display: flex; flex-wrap: wrap; gap: 7px; margin-top: auto; padding-top: 4px; border-top: 1px solid var(--line); }
  .sc-actions button { font-size: 12.5px; font-weight: 600; padding: 6px 11px; border-radius: var(--radius-pill); }
  .sc-actions button.primary { background: var(--blue); border-color: var(--blue); color: #fff; }
  .sc-actions button.primary:hover { filter: brightness(1.08); }
  .sc-chg { font-size: 12px; color: var(--muted); display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }

  .dir-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; margin: 10px 0 6px; }
  @media (max-width: 820px) { .dir-grid { grid-template-columns: 1fr; } }
  .dir-card {
    background: var(--surface);
    backdrop-filter: var(--glass-blur);
    -webkit-backdrop-filter: var(--glass-blur);
    border: 1px solid var(--line); border-radius: var(--radius);
    padding: 15px 16px; box-shadow: var(--shadow-sm), var(--glass-edge);
  }
  .dir-card h3 { margin: 0 0 8px; font-size: 13px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); }
  .dir-links { display: flex; flex-direction: column; gap: 4px; }
  .dir-link {
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    width: 100%; text-align: left;
    padding: 8px 10px;
    background: var(--surface-2);
    border: 1px solid transparent;
    border-radius: var(--radius-sm);
  }
  .dir-link:hover { background: var(--blue-soft); border-color: rgba(100, 143, 255, 0.3); }
  .dir-link b { display: block; font-size: 13.5px; color: var(--text); }
  .dir-link span { display: block; font-size: 12px; color: var(--muted); }
  .dir-link .dl-arr { color: var(--blue-text); font-weight: 700; flex: none; }

  /* Hub cards (fallback directory views) */
  .deptcards { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 14px; margin-top: 12px; }
  .deptcard {
    text-align: left;
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 16px 18px;
    color: var(--text);
    cursor: pointer;
    display: flex; flex-direction: column; gap: 6px;
    box-shadow: var(--shadow-sm);
  }
  .deptcard:hover { border-color: var(--blue); background: var(--surface-2); transform: translateY(-1px); }
  .deptcard b { font-size: 17px; color: var(--gold-text); }
  .hubcard b { color: var(--blue-text); font-size: 15.5px; }
  .deptcard .full { color: var(--muted); font-size: 13px; }
  .deptcard .go { color: var(--blue-text); font-weight: 600; font-size: 13px; margin-top: auto; }
  .deptcard .chg { font-size: 12px; color: var(--muted); }
  .progs { display: flex; flex-wrap: wrap; gap: 5px; }
  .progs span { border: 1px solid var(--line); background: var(--surface-2); border-radius: var(--radius-pill); padding: 2px 8px; font-size: 11.5px; color: var(--muted); }

  /* Tables */
  .tbl-toolbar {
    display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: center;
    padding: 10px 14px;
    background: var(--surface);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    margin: 10px 0 10px;
  }
  .tbl-toolbar .fcount { margin-left: auto; font-size: 12.5px; color: var(--muted); font-weight: 600; }
  .tbl {
    max-height: 580px;
    overflow: auto;
    background: var(--surface);
    backdrop-filter: var(--glass-blur);
    -webkit-backdrop-filter: var(--glass-blur);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    box-shadow: var(--shadow-sm), var(--glass-edge);
    scrollbar-width: thin;
  }
  table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
  th, td { padding: 8px 10px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: middle; }
  th {
    position: sticky; top: 0;
    background: var(--surface-2);
    color: var(--muted);
    font-size: 11.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em;
    cursor: pointer; user-select: none; white-space: nowrap; z-index: 2;
    border-bottom: 1px solid var(--line-strong);
  }
  th:hover { color: var(--text); background: var(--surface-hover); }
  tbody tr { transition: background 0.1s ease; }
  tbody tr:hover { background: var(--surface-hover); }
  tbody tr:last-child td { border-bottom: 0; }
  td { white-space: nowrap; }
  td.wrap-cell { white-space: normal; min-width: 170px; max-width: 280px; line-height: 1.35; }
  td.num, th.num { text-align: right; }
  .tbl-compact td, .tbl-compact th { padding: 6px 10px; }
  .bar { background: var(--surface-2); border: 1px solid var(--line); border-radius: 999px; height: 7px; width: 84px; display: inline-block; vertical-align: middle; margin-right: 7px; overflow: hidden; }
  .bar i { display: block; height: 100%; background: var(--blue); border-radius: 999px; }
  .bar.gold i { background: var(--gold); }
  .bn { display: inline-block; min-width: 44px; text-align: right; font-weight: 600; }
  .sh { display: inline-block; min-width: 48px; text-align: right; color: var(--muted); font-size: 12px; }
  .ut th { white-space: normal; vertical-align: bottom; line-height: 1.25; }
  .ut th.n, .ut td.n { text-align: right; width: 86px; }
  .ut th.b, .ut td.b, .ut th.t, .ut td.t { text-align: left; }
  .ut td.b .bar { width: 112px; }
  .ut tbody tr { cursor: pointer; }
  a.subj, a.lnk { color: var(--blue-text); font-weight: 600; cursor: pointer; }
  a.subj:hover, a.lnk:hover { text-decoration: underline; }
  .st-pill {
    display: inline-flex; align-items: center;
    padding: 2px 8px; border-radius: var(--radius-pill);
    font-size: 11.5px; font-weight: 700;
  }
  .st-open { background: var(--green-soft); color: var(--green-text); }
  .st-closed { background: var(--red-soft); color: var(--red-text); }
  .st-wait { background: var(--amber-soft); color: var(--amber-text); }
  .st-other { background: var(--surface-2); color: var(--muted); }

  /* Faculty cards */
  .fbar { display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: center; margin: 10px 0 12px; }
  .fq { background: var(--surface); border: 1px solid var(--line-strong); color: var(--text); border-radius: var(--radius-sm); padding: 8px 12px; width: min(340px, 100%); }
  .fq-big { width: min(440px, 100%); font-size: 14.5px; padding: 9px 14px; }
  .fchips { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .fcl { color: var(--muted); font-size: 12px; font-weight: 700; }
  .fchip { background: var(--surface); color: var(--muted); border: 1px solid var(--line-strong); border-radius: var(--radius-pill); padding: 4px 10px; cursor: pointer; font-size: 12.5px; font-weight: 600; }
  .fchip small { color: var(--faint); font-weight: 500; }
  .fchip.on { background: var(--blue); border-color: var(--blue); color: #fff; }
  .fchip.on small { color: rgba(255, 255, 255, 0.85); }
  .fcount { color: var(--muted); font-size: 12.5px; font-weight: 500; }
  .faccards { display: grid; grid-template-columns: repeat(auto-fill, minmax(238px, 1fr)); gap: 10px; margin: 10px 0 6px; }
  .faccard {
    text-align: left;
    background: var(--surface);
    backdrop-filter: var(--glass-blur);
    -webkit-backdrop-filter: var(--glass-blur);
    border: 1px solid var(--line);
    border-radius: var(--radius);
    padding: 12px 14px;
    color: var(--text);
    cursor: pointer;
    box-shadow: var(--shadow-sm), var(--glass-edge);
    display: flex; flex-direction: column; gap: 4px;
  }
  .faccard:hover { border-color: var(--blue); background: var(--surface-2); transform: translateY(-1px); }
  .faccard.on { border-color: var(--blue); background: var(--blue-soft); }
  .faccard b { font-size: 14.5px; display: block; color: var(--text); }
  .faccard span { color: var(--muted); font-size: 12.5px; display: block; line-height: 1.4; }
  .faccard span.mod { color: var(--blue-text); font-weight: 600; font-size: 12px; }
  .faccard span.fac-uni { color: var(--text); font-size: 12.5px; margin-top: 2px; }
  .faccard span.fac-same { color: var(--faint); font-size: 12px; }
  .faccard em.fac-out { font-style: normal; font-size: 10.5px; font-weight: 700; padding: 1px 6px; border-radius: 999px; background: var(--purple-soft); color: var(--purple-text); margin-left: 4px; white-space: nowrap; }
  .faccard .two { color: var(--red-text); font-weight: 600; font-size: 11.5px; margin-top: 2px; }
  .same-name { margin: 8px 0 10px; font-size: 12.5px; }

  /* Combine Programs */
  .cphow { background: var(--blue-soft); border: 1px solid rgba(100, 143, 255, 0.28); border-radius: var(--radius); padding: 12px 16px; margin: 8px 0 12px; }
  .cphow ol { margin: 6px 0 0 18px; padding: 0; font-size: 13.5px; }
  .cphow li { margin: 3px 0; }
  .cpquick { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 8px 0 12px; }
  .cpboard { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 18px; }
  @media (max-width: 780px) { .cpboard { grid-template-columns: 1fr; } }
  .cpcol { display: flex; flex-direction: column; min-width: 0; background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); padding: 12px; }
  .cph { margin-bottom: 8px; font-size: 13.5px; }
  .cphr { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
  .cpclear { border: 1px solid var(--gold); color: var(--gold-text); background: var(--gold-soft); font-weight: 600; font-size: 12.5px; padding: 4px 10px; border-radius: var(--radius-pill); }
  .cptools { display: flex; gap: 8px; margin-bottom: 8px; }
  .cptools input { flex: 1; min-width: 0; }
  .cpzone {
    min-height: 230px; max-height: 330px; overflow: auto;
    border: 2px dashed var(--line-strong); border-radius: var(--radius-sm);
    padding: 8px; display: flex; flex-wrap: wrap; align-content: flex-start; gap: 6px;
    background: var(--surface-2); transition: background 0.15s, border-color 0.15s;
  }
  .cpzone.mine { border-color: var(--gold); background: var(--gold-soft); }
  .cpzone.over { border-color: var(--blue); background: var(--blue-soft); }
  .cpcard {
    display: inline-flex; align-items: center; gap: 7px;
    padding: 6px 10px; border-radius: 8px;
    background: var(--surface); border: 1px solid var(--line-strong);
    cursor: grab; user-select: none; font-size: 13px;
  }
  .cpcard:hover { border-color: var(--blue); }
  .cpcard.dragging { opacity: 0.4; }
  .cpcard.af { border-left: 3px solid var(--gold); }
  .cpcard.ph { border-left: 3px solid var(--purple); }
  .cpcard .muted { font-size: 11.5px; }
  .cpx { border: 0; background: transparent; color: var(--muted); padding: 0 3px; font-size: 13px; }
  .cpx:hover { color: var(--red-text); background: transparent; }
  .cpempty { width: 100%; text-align: center; padding: 64px 10px; color: var(--muted); font-size: 14px; }
  .cpsum { width: 100%; font-weight: 700; color: var(--gold-text); margin-bottom: 4px; font-size: 13px; }

  /* Drill-down Modals (Subject, Instructor, Changes) — crisp & mobile-safe */
  .modal-bg {
    position: fixed; inset: 0;
    background: var(--backdrop-bg, rgba(0, 0, 0, 0.58));
    backdrop-filter: blur(6px);
    -webkit-backdrop-filter: blur(6px);
    z-index: 1200;
    display: flex; align-items: center; justify-content: center;
    padding: 16px;
  }
  .modal {
    background: var(--modal-bg);
    backdrop-filter: var(--glass-blur);
    -webkit-backdrop-filter: var(--glass-blur);
    border: 1px solid var(--line-strong);
    border-radius: var(--radius);
    width: min(1060px, 100%);
    max-height: 90vh;
    display: flex; flex-direction: column;
    overflow: hidden;
    box-shadow: var(--shadow-lg), var(--glass-edge);
    color: var(--text);
    animation: fadeIn 0.16s ease;
  }
  .modal.tabbed { height: 88vh; }
  .mtop {
    padding: 14px 18px 10px;
    border-bottom: 1px solid var(--line);
    flex: none;
    background: var(--surface-2);
  }
  .mh { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px 12px; }
  .mh h2 { margin: 0; font-size: 18px; min-width: 0; flex: 1 1 200px; }
  .mh-r { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .mx { font-weight: 600; font-size: 12.5px; padding: 5px 11px; border-radius: var(--radius-pill); white-space: nowrap; }
  .msum { display: flex; flex-wrap: wrap; gap: 6px 14px; margin: 8px 0 0; color: var(--muted); font-size: 13px; }
  .msum b { color: var(--text); }
  .mtools { display: flex; gap: 8px 10px; align-items: center; flex-wrap: wrap; margin-top: 10px; }
  .mbody { overflow: auto; padding: 12px 18px 18px; flex: 1; }
  .mt2 { width: 100%; }
  .mt2 th { position: sticky; top: 0; background: var(--surface-2); z-index: 1; }
  .mt2 td { white-space: normal; }
  .mt2 td:first-child { white-space: nowrap; }
  .mt2 th.n, .mt2 td.n { text-align: right; }
  tbody.cg tr.crs { cursor: pointer; }
  tbody.cg tr.crs:hover td { background: var(--surface-hover); }
  tbody.cg tr.secrow { display: none; }
  tbody.cg.open tr.secrow { display: table-row; }
  tbody.cg tr.crs td { border-top: 1px solid var(--line-strong); }
  tbody.cg tr.secrow td { color: var(--muted); font-size: 12.5px; padding-top: 4px; padding-bottom: 4px; background: var(--surface-2); }
  .car { display: inline-block; width: 14px; color: var(--muted); transition: transform 0.15s; }
  tbody.cg.open .car { transform: rotate(90deg); }
  .mtop .mtabs { margin: 10px 0 0; }

  /* Command Palette (Ctrl+K) */
  .cmdk-bg {
    position: fixed; inset: 0;
    background: var(--backdrop-bg, rgba(0, 0, 0, 0.58));
    backdrop-filter: blur(6px);
    -webkit-backdrop-filter: blur(6px);
    z-index: 1300;
    display: flex; align-items: flex-start; justify-content: center;
    padding: 10vh 14px 20px;
  }
  .cmdk-bg[hidden] { display: none; }
  .cmdk {
    width: min(620px, 100%);
    background: var(--modal-bg);
    backdrop-filter: var(--glass-blur);
    -webkit-backdrop-filter: var(--glass-blur);
    border: 1px solid var(--line-strong);
    border-radius: var(--radius);
    box-shadow: var(--shadow-lg), var(--glass-edge);
    overflow: hidden;
    display: flex; flex-direction: column;
    max-height: 76vh;
    color: var(--text);
  }
  .cmdk-in-wrap { display: flex; align-items: center; gap: 10px; padding: 12px 14px; border-bottom: 1px solid var(--line); }
  .cmdk-in-wrap svg { width: 18px; height: 18px; color: var(--muted); flex: none; }
  .cmdk-in { flex: 1; border: 0; background: transparent; font-size: 15px; color: var(--text); outline: none; box-shadow: none !important; padding: 2px 0; }
  .cmdk-list { overflow-y: auto; padding: 8px 8px 14px; scroll-padding-bottom: 14px; flex: 1; }
  .cmdk-grp { font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.06em; color: var(--faint); padding: 8px 10px 4px; }
  .cmdk-item {
    width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 10px;
    padding: 8px 10px; border: 0; border-radius: 8px; background: transparent; text-align: left;
  }
  .cmdk-item:hover, .cmdk-item.hi { background: var(--blue-soft); color: var(--blue-text); }
  .cmdk-item b { display: block; font-size: 13.5px; color: inherit; }
  .cmdk-item span { display: block; font-size: 12px; color: var(--muted); }
  .cmdk-item .ck-tag { font-size: 11px; color: var(--faint); background: var(--surface-2); border: 1px solid var(--line); border-radius: var(--radius-pill); padding: 2px 8px; flex: none; }
  .cmdk-foot { display: flex; gap: 14px; padding: 8px 14px; border-top: 1px solid var(--line); font-size: 11.5px; color: var(--faint); background: var(--surface-2); }

  /* Footer */
  footer {
    border-top: 1px solid var(--line);
    padding: 18px 26px 26px;
    color: var(--muted);
    font-size: 12.5px;
    line-height: 1.55;
    max-width: 1280px;
    width: 100%;
    margin: 0 auto;
    padding-right: 84px;
  }

  /* Responsive mobile layout */
  @media (max-width: 1024px) {
    .sidebar { transform: translateX(-100%); box-shadow: var(--shadow-lg); }
    body.nav-open .sidebar { transform: translateX(0); }
    .sb-x { display: inline-flex; }
    .main-col { margin-left: 0; }
    .menu-btn { display: inline-flex; }
    .content { padding: 16px 14px 88px; }
    footer { padding: 16px 14px 84px; }
    .topbar { padding: 0 12px; gap: 6px; }
    .topbar .ask-ctx span.ask-txt { display: none; }
    .topbar .themeicon { display: none; }
    .term-pick select { max-width: 155px; padding: 5px 8px; font-size: 12.5px; }
    .mpill.wait { max-width: 100%; }
  }
  @media (max-width: 600px) {
    .topbar { gap: 5px; }
    .breadcrumb { font-size: 12.5px; }
    .term-pick select { max-width: 132px; font-size: 12px; }
    .modal-bg { padding: 8px; }
    .modal { border-radius: 12px; max-height: 94vh; }
    .modal.tabbed { height: 94vh; }
    .mtop { padding: 12px 12px 8px; }
    .mbody { padding: 10px 12px 14px; }
    .mh h2 { font-size: 16px; flex-basis: 100%; }
    .sc-nums { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .tbl-toolbar .fcount { margin-left: 0; width: 100%; }
  }
</style></head>
<body>
<div class="app">
  <aside class="sidebar" id="sidebar" aria-label="Dashboard navigation">
    <button type="button" class="sb-brand" id="sbBrand">
      <div class="sb-logo" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19V5"/><path d="M4 19h16"/><rect x="8" y="11" width="3" height="6" rx="1"/><rect x="13" y="7" width="3" height="10" rx="1"/><rect x="18" y="13" width="2.5" height="4" rx="1"/></svg>
      </div>
      <div class="sb-bt"><strong>Enrollment</strong></div>
      <span class="sb-x" id="sbClose" aria-label="Close navigation">✕</span>
    </button>
    <div class="sb-theme-top">
      <span class="sb-tl">Theme</span>
      <div class="themesw" role="group" aria-label="Color theme">
        <button type="button" data-t="liquid" title="macOS Tahoe Liquid Glass (Clear)">◉ Clear</button>
        <button type="button" data-t="liquid-tinted" title="macOS Tahoe Liquid Glass (Tinted — higher opacity for readability)">◑ Tinted</button>
        <button type="button" data-t="glass" title="Translucent obsidian glass theme">✦ Glass</button>
        <button type="button" data-t="charcoal" title="Translucent neutral charcoal glass theme">▪ Charcoal</button>
        <button type="button" data-t="random" title="Crisp dark vibrant frosted theme">◈ Random</button>
        <button type="button" data-t="frost" title="Bright translucent frosted glass theme">○ Frost</button>
        <button type="button" data-t="dark" title="Classic solid dark theme">🌙 Dark</button>
        <button type="button" data-t="light" title="Crisp light theme">☀️ Light</button>
      </div>
    </div>
    <div class="sb-search-wrap">
      <button type="button" class="sb-search" id="sbSearch" aria-label="Quick search (Ctrl+K)">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
        <span class="sb-stxt">Jump to page, subject…</span>
        <kbd>Ctrl K</kbd>
      </button>
    </div>
    <nav class="sb-nav" id="sbNav" aria-label="Sections"></nav>
    <div class="sb-foot">
      <p class="live" id="live-status" role="status">Checking latest update…</p>
    </div>
  </aside>
  <div class="sb-backdrop" id="sbBackdrop"></div>

  <div class="main-col">
    <header class="topbar">
      <button type="button" class="menu-btn" id="menuBtn" aria-label="Open navigation menu">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 7h16M4 12h16M4 17h16"/></svg>
      </button>
      <div class="breadcrumb" id="breadcrumb"></div>
      <span class="top-live" id="top-live" role="status" hidden></span>
      <div class="top-right">
        <button type="button" class="icon-btn top-cmdk" id="topCmdk" aria-label="Quick search">🔍</button>
        <span id="topAsk"></span>
        <div class="term-pick"><label for="term">Semester</label><select id="term" aria-label="Select semester"></select></div>
        <select id="themeSelect" class="theme-select" aria-label="Choose theme" title="Choose color theme">
          <option value="liquid">◉ Liquid Clear</option>
        <option value="liquid-tinted">◑ Liquid Tinted</option>
          <option value="glass">✦ Glass</option>
          <option value="charcoal">▪ Charcoal</option>
          <option value="random" selected>◈ Random</option>
          <option value="frost">○ Frost</option>
          <option value="dark">🌙 Dark</option>
          <option value="light">☀️ Light</option>
        </select>
      </div>
    </header>

    <main class="content" id="mainContent">
      <div class="page-head">
        <div class="page-head-main">
          <div class="eyebrow" id="pageEyebrow"></div>
          <h1 id="pageTitle">Enrollment</h1>
          <p class="page-sub" id="pageSub"></p>
        </div>
        <div class="meta-pills" id="meta"></div>
      </div>
      <div id="filterSlot"></div>
      <div id="kpiSlot">
        <div class="kpis" id="ukpis"></div>
        <div class="deptbox" id="deptbox"><div class="kpis" id="kpis"></div></div>
        <div class="colbox" id="colbox"><div class="kpis" id="ckpis"></div></div>
        <button type="button" class="kpi-toggle" id="kpiToggle" hidden aria-expanded="false">Details ▾</button>
      </div>
      <div id="insightSlot">
        <div class="insight" id="insight"></div>
        <div class="insight gold" id="cinsight"></div>
      </div>
      <div id="jumpBarSlot"></div>
      <div id="panes"></div>
    </main>
    <footer id="footer"></footer>
  </div>
</div>

<div class="cmdk-bg" id="cmdkBg" hidden>
  <div class="cmdk" role="dialog" aria-modal="true" aria-label="Quick jump search">
    <div class="cmdk-in-wrap">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
      <input type="text" class="cmdk-in" id="cmdkIn" placeholder="Search pages, subjects (e.g. BIOL), courses (e.g. BUIS 260), or instructors…" autocomplete="off">
      <kbd>Esc</kbd>
    </div>
    <div class="cmdk-list" id="cmdkList"></div>
    <div class="cmdk-foot"><span>↑↓ Navigate</span><span>↵ Open</span><span>Esc Close</span></div>
  </div>
</div>
<script id="data" type="application/json">__DATA__</script>
<script>
const DATA = JSON.parse(document.getElementById("data").textContent);
const TEMPLATE = __TEMPLATE__, TEMPLATE_LIGHT = __TEMPLATE_LIGHT__;
const isLight = () => document.documentElement.dataset.theme === "light" || document.documentElement.dataset.theme === "frost";
const C = __COLORS__;
const SUBJ_COLORS = {ACCT: C.blue, BUIS: C.magenta, ECON: C.gold, FINA: C.purple, INSS: C.orange, DANL: "#009D9A", PHIS: C.gold, PHIT: C.purple,
                     MGMT: "#A6C8FF", MKTG: "#FF7EB6", HURD: "#08BDBA", PUAD: "#D4BBFF"};
const TABS = ["University", "Departments", "Subjects at a glance", "Overview", "Growth", "Courses", "Schedule", "University schedule", "University enrollment", "Subject group", "University changes", "University semesters", "Faculty search", "Rooms", "Changes", "All sections",
              "Compare semesters", "PHIS & PHIT", "AFISE Faculty", "Data health",
              "Colleges", "College overview", "College growth", "College courses", "College schedule", "College rooms", "College changes",
              "College sections", "College semesters", "College faculty"];
let state = {lastHub: "University", term: DATA.newest || (DATA.terms[0] || {}).name, subjects: Object.keys(DATA.subjects), tab: "University", fac: null, inclWinter: false, inclSummer: false,
             cob: ((DATA.colleges || {})["College of Business"] || []).slice()};

// ---------- formatting ----------
const nf = new Intl.NumberFormat("en-US");
const fmt = v => (v == null ? "n/a" : nf.format(Math.round(v)));
const pct = v => (v == null || isNaN(v) ? "n/a" : Math.round(v * 100) + "%");
const signed = v => (v > 0 ? "+" : v < 0 ? "−" : "") + nf.format(Math.abs(Math.round(v)));
const MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
function parseStamp(s) { const [d, t] = String(s).split(" "); const [y, m, dd] = d.split("-").map(Number);
  const [hh, mm] = (t || "0:0").split(":").map(Number); return {y, m, dd, hh, mm, hasTime: !!t}; }
function fmtDay(s) { const p = parseStamp(s); let out = `${MONTHS[p.m - 1]} ${p.dd}, ${p.y}`;
  if (p.hasTime) { const h = p.hh % 12 || 12; out += `, ${h}:${String(p.mm).padStart(2, "0")} ${p.hh < 12 ? "AM" : "PM"}`; } return out; }
function shortDay(s) { const p = parseStamp(s); return `${MONTHS[p.m - 1]} ${p.dd}`; }
const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const sum = a => a.reduce((x, y) => x + (y || 0), 0);

// ---------- charts: the same D3 code as the Streamlit app, one small frame per chart ----------
function chart(el, kind, spec, height) {
  const f = document.createElement("iframe"); f.className = "chart"; f.loading = "lazy";
  f.setAttribute("allowtransparency", "true");
  f.style.height = (height + 8) + "px";
  f.srcdoc = (isLight() ? TEMPLATE_LIGHT : TEMPLATE).replace("__SPEC__", JSON.stringify({...spec, height}).replace(/<\//g, "<\\/")).replace("__KIND__", kind);
  el.appendChild(f);
}
function hbar(el, labels, values, o = {}) {
  const rh = o.rowHeight || 26;
  chart(el, "hbar", {labels: labels.map(String), values, xLabel: o.xLabel || "", fmt: o.fmt || ",.0f", suffix: o.suffix || "",
    signed: o.signed !== undefined ? o.signed : false, prefix: "", highlight: o.highlight || [], colors: o.colors || null},
    40 + rh * labels.length + 30);
}
function line(el, dates, series, o = {}) {
  chart(el, "line", {x: dates.map(String), xType: o.categories ? "point" : "time", step: false, band: null,
    series: series.map(s => ({label: s.label, color: s.color, values: s.values, dashed: !!s.dashed, annotate: s.annotate === undefined ? true : s.annotate})),
    yLabel: o.yLabel || "", fmt: o.fmt || ",.0f", suffix: o.suffix || "", refLine: null,
    dateFmt: o.dateFmt || "%b %-d", tipDateFmt: o.dateFmt || "%b %-d"}, o.height || 320);
}
function heat(el, rows, cols, values, o = {}) {
  const rh = o.rowHeight || 24;
  chart(el, "heatmap", {rows: rows.map(String), cols: cols.map(String), colsAreDates: false, values,
    fmt: o.fmt || ",.0f", suffix: o.suffix || "", center: 0, legendLabel: o.legend || "", lowColor: C.orange,
    highColor: o.color || C.blue, clampQuantile: 0.95, showValues: o.showValues || "all", signed: !!o.signed,
    calendar: false, hide: rows.map(() => cols.map(() => false)), text: o.text || null, tips: null,
    extremes: !!o.extremes, legendTicks: null, missingLabel: o.missing || "Not listed", sequential: !o.signed},
    58 + rh * rows.length + 48);
}
function bar(el, dates, values, o = {}) {
  chart(el, "bar", {x: dates, isDate: true, values, overlay: null, yLabel: "", fmt: o.fmt || "+,.0f", suffix: "",
    valueLabel: o.valueLabel || "Change", upColor: null, downColor: null}, 300);
}

// ---------- small DOM helpers ----------
function h(tag, attrs = {}, html = "") { const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); if (html) e.innerHTML = html; return e; }
function add(pane, tag, html, cls) { const e = h(tag, cls ? {class: cls} : {}, html); pane.appendChild(e); return e; }
function box(pane) { const d = h("div"); pane.appendChild(d); return d; }
function cols2(pane) { const d = h("div", {class: "cols"}); const a = h("div"), b = h("div"); d.append(a, b); pane.appendChild(d); return [a, b]; }
function statusBadge(st) {
  const s = String(st || "").trim();
  if (!s) return "";
  const l = s.toLowerCase();
  const cls = l === "open" ? "st-open" : l === "closed" ? "st-closed" : l.includes("wait") ? "st-wait" : "st-other";
  return `<span class="st-pill ${cls}">${esc(s)}</span>`;
}
function table(pane, rows, columns) {
  // columns: [{k, label, num, fmt, bar}]
  const wrap = h("div", {class: "tbl"}); const t = h("table"); const thead = h("thead"); const tr = h("tr");
  let sortK = null, asc = true;
  const ths = columns.map(c => {
    const th = h("th", c.num ? {class: "num"} : {}, esc(c.label));
    th.onclick = () => { asc = sortK === c.k ? !asc : (c.num ? false : true); sortK = c.k; draw(); };
    tr.appendChild(th);
    return [c, th];
  });
  thead.appendChild(tr); t.appendChild(thead); const tb = h("tbody"); t.appendChild(tb); wrap.appendChild(t); pane.appendChild(wrap);
  function draw() {
    ths.forEach(([c, th]) => {
      th.textContent = c.label + (sortK === c.k ? (asc ? " ▲" : " ▼") : "");
    });
    const rs = rows.slice(); if (sortK) rs.sort((a, b) => { const x = a[sortK], y = b[sortK];
      const r = (x == null) - (y == null) || (typeof x === "number" ? x - y : String(x).localeCompare(String(y))); return asc ? r : -r; });
    if (!rs.length) {
      tb.innerHTML = `<tr><td colspan="${columns.length}" style="text-align:center;color:var(--muted);padding:20px">No rows match the current filters.</td></tr>`;
      return;
    }
    tb.innerHTML = rs.map(r => "<tr>" + columns.map(c => { const v = r[c.k];
      if (c.bar) return `<td><span class="bar"><i style="width:${Math.min(100, Math.round((v || 0) * 100))}%"></i></span><span class="tabnum">${pct(v)}</span></td>`;
      if (c.k === "st" && !c.fmt) return `<td>${statusBadge(v)}</td>`;
      const isTitle = c.k === "t";
      const cls = [c.num ? "num" : "", isTitle ? "wrap-cell" : ""].filter(Boolean).join(" ");
      return `<td${cls ? ` class="${cls}"` : ""}>${esc(c.fmt ? c.fmt(v) : (v == null ? "" : v))}</td>`; }).join("") + "</tr>").join("");
  }
  draw(); return {rows, draw};
}

// ---------- data for the current choice ----------
// Blue tiles: lighter when a subject's seats are emptier, darker when fuller (IBM blue ramp)
function d3color(fill) {
  const ramp = ["#A6C8FF", "#78A9FF", "#4589FF", "#0F62FE", "#0043CE"];
  return fill == null ? "#6F6F6F" : ramp[Math.min(4, Math.floor(Math.max(0, fill) / 20))];
}
// A click inside a chart frame (treemap tiles) asks the page to open that subject's classes
let PICK = null;
window.addEventListener("message", e => { if (e.data && e.data.type === "pick" && PICK) PICK(e.data.key); });

// One table of subjects (from the hourly collection) with their university shares; a click opens the class pop-up.
// Used by the AFISE Overview and by PHIS & PHIT, so both read the same way as the University enrollment table.
function glanceTable(p, t, subj, title, o = {}) {
  add(p, "h2", title);
  add(p, "p", `<b>Click a ${o.noun || "subject"}</b> to see its classes, sections, instructors and enrollment. Shares are of every registration and credit hour at Bowie State on the latest university collection.`, "cap");
  const uk = t.uni ? t.uni.dates.length - 1 : -1;
  const uT = "uT" in o ? o.uT : (uk >= 0 ? t.uni.university[uk] : null), uC = "uC" in o ? o.uC : (uk >= 0 && t.uni.uni_ch ? t.uni.uni_ch[uk] : null);
  const ar = subj.map(r => ({...r, ch: Math.round(r.ch), rs: uT ? r.enrolled / uT * 100 : null, cs: uC ? r.ch / uC * 100 : null}));
  const mE = Math.max(...ar.map(r => r.enrolled), 1), mC = Math.max(...ar.map(r => r.ch), 1);
  const bar = (v, m, txt) => `<span class="bar"><i style="width:${Math.round((v || 0) / m * 100)}%"></i></span><span class="bn">${txt}</span>`;
  const tw = h("div", {class: "tbl"}); p.appendChild(tw);
  tw.innerHTML = `<table class="ut"><thead><tr><th class="t">${o.noun === "program" ? "Program" : "Subject"}</th><th class="n">Courses</th><th class="n">Sections</th><th class="b">Registrations (share of the university)</th><th class="b">Credit hours (share of the university)</th><th class="b">Seats filled</th></tr></thead><tbody>` +
    ar.map(r => `<tr data-s="${esc(r.s)}" title="Click to see ${esc(r.s)}'s classes"><td class="t"><a class="subj">${esc(r.s)}</a> <span class="muted">${esc(DATA.subjects[r.s] || (DATA.extra || {})[r.s] || (DATA.college_names || {})[r.s] || "")}</span></td><td class="n">${r.courses}</td><td class="n">${r.sections}</td>` +
      `<td class="b">${bar(r.enrolled, mE, fmt(r.enrolled))}<span class="sh">${r.rs == null ? "" : r.rs.toFixed(1) + "%"}</span></td>` +
      `<td class="b">${bar(r.ch, mC, fmt(r.ch))}<span class="sh">${r.cs == null ? "" : r.cs.toFixed(1) + "%"}</span></td>` +
      `<td class="b">${r.fill == null ? "" : bar(r.fill * 100, 100, Math.round(r.fill * 100) + "%")}</td></tr>`).join("") + "</tbody></table>";
  tw.querySelectorAll("tbody tr").forEach(tr => tr.onclick = () => { const r = ar.find(x => x.s === tr.dataset.s);
    subjectModal(t, r.s, {sec: r.sections, e: r.enrolled, rs: r.rs || 0, ch: r.ch, f: r.fill == null ? null : r.fill * 100}, (o.secsOf || afiseSecs)(t, r.s)); });
  return ar;
}

// Dec 25, 2026 is the first day every subject was counted in full (all pages of results), so
// change tracking starts that day; earlier days are left out of comparisons.
const FULL_COUNT_DAY = "2026-12-25";
// How the university's registrations moved since the previous all-subjects collection day.
// Days before Dec 25, 2026 read only the first 50 results of a subject, so a jump from such a day is flagged.
function uniChangeH(t, tail) {
  const uh = t.uni_hist; if (!uh) return "first collection" + tail;
  const k = uh.dates.length - 1;
  if (k < 1 || uh.dates[k - 1] < FULL_COUNT_DAY) return `change tracking starts ${FULL_COUNT_DAY}` + tail;
  return sinceH(uh.tot_e[k] - uh.tot_e[k - 1], `since ${uh.dates[k - 1]}${tail}`);
}
function uniChange(t) {
  const uh = t.uni_hist; if (!uh) return "first collection";
  const k = uh.dates.length - 1;
  if (k < 1 || uh.dates[k - 1] < FULL_COUNT_DAY) return `change tracking starts ${FULL_COUNT_DAY}`;
  return `${signed(uh.tot_e[k] - uh.tot_e[k - 1])} since ${uh.dates[k - 1]}`;
}

// The AFISE subjects currently selected with the buttons at the top, and a label for them
const AFISE_CODES = ["ACCT", "BUIS", "ECON", "FINA", "INSS", "DANL"];
function selAfise() { return AFISE_CODES.filter(s => state.subjects.includes(s)); }
function afiseLabel(sel) { return sel.length === AFISE_CODES.length ? "AFISE" : `AFISE (${sel.join(", ") || "none"})`; }

// Pop-up with one subject's classes (University enrollment tab)
function afiseSecs(t, subj) {
  // AFISE sections from the hourly collection, in the pop-up's row format, with instructor and status
  return t.sections.filter(x => x.s === subj).map(x => [x.cat, x.t, x.sec, x.st, x.m, x.e, x.cap, x.ins2]);
}
// A button that opens the chat with a ready question (only when the chat is available)
const askBtn = q => DATA.chat_url ? `<button type="button" class="ask-ctx" data-q="${esc(q)}" title="Opens the chat with this question">💬 Ask AI about this</button>` : "";
function subjectModal(t, subj, sum, own) {
  const secs = own || (t.uni_secs || {})[subj] || [];
  document.querySelector(".modal-bg")?.remove();
  const bg = h("div", {class: "modal-bg"}), m = h("div", {class: "modal", role: "dialog", "aria-modal": "true"});
  bg.appendChild(m); document.body.appendChild(bg);
  const close = () => { bg.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = e => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey); bg.onclick = e => { if (e.target === bg) close(); };
  const courses = {};
  secs.forEach(([cat, title, sec, comp, meet, e, cap, ins]) => { const c = courses[cat] || (courses[cat] = {cat, title, n: 0, e: 0, cap: 0, rows: [], ins: new Set()});
    if (!c.title && title) c.title = title; c.n++; c.e += e || 0; c.cap += cap || 0; c.rows.push({sec, comp, meet, e, cap, ins});
    if (ins) c.ins.add(ins); });
  const list = Object.values(courses).sort((a, b) => a.cat.localeCompare(b.cat, undefined, {numeric: true}));
  const fillTxt = (e, c) => c ? Math.round(e / c * 100) + "%" : "";
  // Fixed top (title, summary, close, find, expand) and a scrolling list below it, so Close is always in reach
  const open = list.length <= 4;          // short lists start with every section showing
  m.innerHTML = `<div class="mtop"><div class="mh"><h2>${esc(subj)} classes · ${esc(t.name)}</h2><div class="mh-r">${askBtn(`Tell me about ${subj} in ${t.name}: its biggest courses, which sections are full, and who teaches the most students.`)}<button class="mx" aria-label="Close">✕ Close</button></div></div>` +
    (sum ? `<div class="msum"><span><b>${list.length}</b> courses</span><span><b>${sum.sec}</b> sections</span><span><b>${fmt(sum.e)}</b> registrations (${sum.rs.toFixed(1)}% of the university)</span><span><b>${fmt(sum.ch)}</b> credit hours</span><span><b>${sum.f == null ? "–" : Math.round(sum.f) + "%"}</b> of seats filled</span></div>` : "") +
    (list.length ? `<div class="mtools"><input type="search" class="mq" placeholder="Find a course, title or instructor"><button class="mall">${open ? "Hide sections" : "Show all sections"}</button><span class="muted">Click a course to show or hide its sections.</span></div>` : "") +
    `</div><div class="mbody">` +
    (list.length ? `<table class="mt2"><thead><tr><th>Course</th><th>Title</th><th>Instructor</th><th class="n">Sections</th><th class="n">Enrolled</th><th class="n">Seats</th><th class="n">Filled</th></tr></thead>` +
      list.map((c, i) => `<tbody class="cg${open ? " open" : ""}" data-q="${esc([subj, c.cat, c.title, ...c.ins].join(" ").toLowerCase())}"><tr class="crs"><td><span class="car">▸</span><b>${esc(subj)} ${esc(c.cat)}</b></td><td>${esc(c.title || "")}</td><td>${esc([...c.ins].join(", "))}</td><td class="n">${c.n}</td><td class="n">${fmt(c.e)}</td><td class="n">${fmt(c.cap)}</td><td class="n">${fillTxt(c.e, c.cap)}</td></tr>` +
        c.rows.map(x => `<tr class="secrow"><td>Section ${esc(x.sec)}</td><td>${esc([x.comp, x.meet].filter(Boolean).join(" · "))}</td><td>${esc(x.ins || "")}</td><td></td><td class="n">${fmt(x.e)}</td><td class="n">${fmt(x.cap)}</td><td class="n">${fillTxt(x.e, x.cap)}</td></tr>`).join("") + "</tbody>").join("") +
      "</table>" + (list.some(c => !c.title) || secs.every(x => !x[7]) ? `<p class="cap">Course titles and instructors appear after the next all-subjects collection.</p>` : "")
      : `<p class="note">The class list for ${esc(subj)} fills in after the next all-subjects collection.</p>`) + `</div>`;
  m.querySelector(".mx").onclick = close; m.querySelector(".mx").focus();
  const groups = [...m.querySelectorAll("tbody.cg")], allBtn = m.querySelector(".mall");
  groups.forEach(gb => gb.querySelector(".crs").onclick = () => gb.classList.toggle("open"));
  if (allBtn) allBtn.onclick = () => { const show = !groups.every(gb => gb.classList.contains("open"));
    groups.forEach(gb => gb.classList.toggle("open", show)); allBtn.textContent = show ? "Hide sections" : "Show all sections"; };
  const mq = m.querySelector(".mq");
  if (mq) mq.oninput = () => { const v = mq.value.trim().toLowerCase();
    groups.forEach(gb => { gb.style.display = !v || gb.dataset.q.includes(v) ? "" : "none"; if (v) gb.classList.add("open"); }); };
}

// Instructors teaching any of these subjects in a semester, from the all-subjects collection (AFISE subjects
// fall back to the hourly AFISE sections). Sections with no named instructor share one card.
const FAC_TBA = "Staff / not assigned yet", FAC_TBA_RE = /staff|to be announced|\btba\b/i;
const FORMATS = ["In person", "Online", "Hybrid"];
// The class search lists instructors as first initial and last name ("J Smith"), so two people with the
// same initial and last name look like one. A clear sign of that: the "one" instructor teaches two
// different classes at overlapping times. Left out, because one person can teach them together: sections at
// exactly the same times (cross-listed), sections of the same course, and classes that start at the same time.
const SAME_NAME_NOTE = "The class search lists each instructor by first initial and last name only, so two people with the same initial and last name (for example two different \"J Smith\"s) appear here as one instructor. There is no way to tell them apart from the class search.";
function meetSlots(meet) {
  const out = [], toMin = (h, m, ap) => (h % 12 + (/p/i.test(ap) ? 12 : 0)) * 60 + m;
  (meet || "").split(";").forEach(part => {
    const m = part.match(/^\s*([A-Za-z ]+?)\s*:\s*(\d{1,2}):(\d{2})\s*([AP]M)\s*-\s*(\d{1,2}):(\d{2})\s*([AP]M)/i);
    if (!m) return;
    const a = toMin(+m[2], +m[3], m[4]), b = toMin(+m[5], +m[6], m[7]);
    m[1].trim().split(/\s+/).forEach(d => out.push({d, a, b}));
  });
  return out;
}
function maybeTwoPeople(rows) {
  const slots = rows.map(r => ({r, s: meetSlots(r.meet)})).filter(x => x.s.length);
  for (let i = 0; i < slots.length; i++) for (let j = i + 1; j < slots.length; j++) {
    const A = slots[i], B = slots[j];
    if ((A.r.meet || "").trim() === (B.r.meet || "").trim()) continue;      // identical times: cross-listed
    if (A.r.s === B.r.s && A.r.cat === B.r.cat) continue;                    // sections of one course, taught together
    for (const x of A.s) for (const y of B.s)                                 // same start: a combined or paired class
      if (x.d === y.d && x.a !== y.a && x.a < y.b && y.a < x.b) return `${A.r.s} ${A.r.cat}-${A.r.sec} (${A.r.meet}) and ${B.r.s} ${B.r.cat}-${B.r.sec} (${B.r.meet})`;
  }
  return null;
}
// "In person" when a section has set meeting times, "Online" when it has none (no room is listed for the
// whole university); AFISE sections use the hourly collection's own format, which also knows hybrids.
function formatOf(meet, known) {
  if (known) return known;
  return !meet || /to be announced|\btba\b/i.test(meet) ? "Online" : "In person";
}
function facultyOf(t, subjects) {
  const rows = [], known = {}, secNbr = {};
  const nk = x => { const s = String(x || "").trim(); return /^\d+$/.test(s) ? (s.replace(/^0+/, "") || "0") : s; };
  (t.sections || []).forEach(x => {
    const kk = `${x.s} ${nk(x.cat)}-${nk(x.sec)}`;
    if (x.mod) known[kk] = x.mod;
    if (x.n) secNbr[kk] = String(x.n);
  });
  subjects.forEach(sj => (((t.uni_secs || {})[sj]) || afiseSecs(t, sj)).forEach(([cat, title, sec, comp, meet, e, cap, ins, nbr]) => {
    const kk = `${sj} ${nk(cat)}-${nk(sec)}`;
    rows.push({s: sj, cat, title, sec, comp, meet, mod: formatOf(meet, known[kk]),
               e: e || 0, cap: cap || 0, n: nbr != null ? String(nbr) : (secNbr[kk] || ""),
               ins: !(ins || "").trim() || FAC_TBA_RE.test(ins) ? FAC_TBA : ins.trim()});
  }));
  return groupFaculty(rows);
}
// One card per instructor (sections with no named instructor share one), most registrations first
function groupFaculty(rows) {
  const fac = {};
  rows.forEach(x => { const f = fac[x.ins] || (fac[x.ins] = {n: x.ins, rows: [], e: 0, cap: 0, subj: new Set()});
    f.rows.push(x); f.e += x.e; f.cap += x.cap; f.subj.add(x.s); });
  Object.values(fac).forEach(f => { f.two = f.n === FAC_TBA ? null : maybeTwoPeople(f.rows); });
  return {rows, fl: Object.values(fac).sort((a, b) => (a.n === FAC_TBA) - (b.n === FAC_TBA) || b.e - a.e)};
}
const pctTxt = (e, c) => c ? Math.round(e / c * 100) + "%" : "–";
function facCardsHtml(fl) {
  return fl.map((f, i) => `<button class="faccard" data-i="${i}"><b>${esc(f.n)}</b><span>${fmt(f.e)} registrations · ${f.rows.length} section${f.rows.length === 1 ? "" : "s"} · ${pctTxt(f.e, f.cap)} filled</span><span class="mod">${[...f.subj].sort().join(", ")}</span>${f.two ? '<span class="two">⚠ May be two people with this name</span>' : ""}</button>`).join("");
}
// The red warning inside a pop-up, for a name that looks like two people
function twoPeopleNote(p, clash) {
  if (!clash) return;
  add(p, "div", `<b>⚠ This may be two different people.</b> One "instructor" with this name is listed for two classes that meet at overlapping times: ${esc(clash)}. One person can't teach both, so these are likely two instructors with the same first initial and last name. Their numbers are combined here.`, "warn-red");
}
// Online, in person and hybrid classes: section counts and registrations side by side.
function formatCharts(p, rows) {
  const kinds = FORMATS.filter(k => rows.some(r => r.mod === k));
  if (!kinds.length) return;
  const secs = kinds.map(k => rows.filter(r => r.mod === k).length), regs = kinds.map(k => rows.filter(r => r.mod === k).reduce((x, r) => x + (r.e || 0), 0));
  const col = {"In person": C.blue, "Online": C.gold, "Hybrid": C.purple};
  add(p, "h2", "Online and in-person classes");
  add(p, "p", kinds.map((k, i) => `<b>${k}:</b> ${secs[i]} class${secs[i] === 1 ? "" : "es"} (${fmt(regs[i])} registrations)`).join(" · "));
  const [a, b] = cols2(p);
  hbar(box(a), kinds, secs, {xLabel: "Classes (sections)", rowHeight: 26, colors: kinds.map(k => col[k])});
  hbar(box(b), kinds, regs, {xLabel: "Registrations", rowHeight: 26, colors: kinds.map(k => col[k])});
  add(p, "p", "In person means the class has set meeting days and times; online means it has none. AFISE classes use the class search's own format, which also shows hybrid classes.", "cap");
}

// Index of every named instructor's sections across the entire university (hourly data preferred, deduplicated).
// Normalizes leading zeros in cat/sec ("001" == "1") and deduplicates uni_secs ONLY against t.sections so distinct
// cross-listed/duplicate class numbers within uni_secs remain intact and match University Faculty Search exactly.
function buildUniFacIndex(t) {
  const byIns = {}, secSeen = new Set(), known = {};
  const nk = x => { const s = String(x || "").trim(); return /^\d+$/.test(s) ? (s.replace(/^0+/, "") || "0") : s; };
  const keyOf = r => `${r.ins}|${r.s} ${nk(r.cat)}-${nk(r.sec)}`;
  const addRow = (r, fromSec) => {
    if (!r.ins || FAC_TBA_RE.test(r.ins)) return;
    const key = keyOf(r);
    if (fromSec) secSeen.add(key);
    else if (secSeen.has(key)) return;
    (byIns[r.ins] = byIns[r.ins] || []).push(r);
  };
  (t.sections || []).forEach(x => { if (x.mod) known[`${x.s} ${nk(x.cat)}-${nk(x.sec)}`] = x.mod; });
  (t.sections || []).forEach(x => addRow({
    s: x.s, cat: x.cat, title: x.t, sec: x.sec, comp: x.st || "", meet: x.m,
    mod: x.mod || formatOf(x.m), e: x.e || 0, cap: x.cap || 0, n: x.n ? String(x.n) : "", ins: (x.ins || "").trim()
  }, true));
  Object.entries(t.uni_secs || {}).forEach(([sj, list]) => list.forEach(([cat, title, sec, comp, meet, e, cap, ins, nbr]) => addRow({
    s: sj, cat, title, sec, comp, meet, mod: formatOf(meet, known[`${sj} ${nk(cat)}-${nk(sec)}`]),
    e: e || 0, cap: cap || 0, n: nbr != null ? String(nbr) : "", ins: (ins || "").trim()
  }, false)));
  return byIns;
}

// Multi-line growth view for an instructor's Over time tab:
// 1) Total vs In-program vs Outside tracked registrations (when outside hourly-tracked classes exist)
// 2) Growth over time for EVERY hourly-tracked class the instructor teaches (plus a compact change table)
function renderFacultyOverTime(pn, t, rows, scopeLabel, fallbackOver) {
  const dates = t.dates || [], sd = t.sec_daily || {};
  const tracked = rows.filter(r => r.n && sd[r.n]).sort((a, b) => (b.e || 0) - (a.e || 0));
  const untracked = rows.filter(r => !r.n || !sd[r.n]);
  if (dates.length < 2) {
    add(pn, "div", "Growth over time appears once at least two days have been collected.", "note");
    return;
  }
  if (!tracked.length) {
    if (fallbackOver && fallbackOver.values && fallbackOver.values.some(v => v)) {
      add(pn, "h2", "Registrations over time");
      line(box(pn), fallbackOver.dates, [{label: "Registrations", color: C.blue, values: fallbackOver.values, annotate: "latest"}], {yLabel: "Registrations"});
    } else {
      add(pn, "div", "These classes come from the daily all-subjects snapshot rather than hourly tracking, so multi-day growth lines are not available yet.", "note");
    }
    return;
  }
  const sumSeries = list => dates.map((_, i) => list.reduce((acc, r) => acc + (sd[r.n][i] || 0), 0));
  const inList = scopeLabel ? tracked.filter(r => r.scope === scopeLabel) : tracked;
  const outList = scopeLabel ? tracked.filter(r => r.scope !== scopeLabel) : [];
  const hasSplit = inList.length > 0 && outList.length > 0;
  const totSeries = sumSeries(tracked);
  add(pn, "h2", hasSplit ? "Total, in-program & outside growth over time" : "Total registrations over time");
  if (hasSplit) {
    const outSubj = [...new Set(outList.map(r => r.s))].sort().join(", ");
    line(box(pn), dates, [
      {label: "Total (all tracked)", color: C.blue, values: totSeries, annotate: "latest"},
      {label: `In ${scopeLabel}`, color: C.gold, values: sumSeries(inList), annotate: "latest"},
      {label: `Outside (${outSubj})`, color: C.purple, values: sumSeries(outList), dashed: true, annotate: "latest"},
    ], {yLabel: "Registrations", height: 290});
    add(pn, "p", `Includes ${inList.length} ${scopeLabel} class${inList.length === 1 ? "" : "es"} and ${outList.length} outside class${outList.length === 1 ? "" : "es"} (${outSubj}). Purple dashed line shows outside-program growth separately so ${scopeLabel} totals stay clear.`, "cap");
  } else {
    line(box(pn), dates, [
      {label: scopeLabel && outList.length ? `Outside (${[...new Set(outList.map(r => r.s))].sort().join(", ")})` : "Total tracked registrations",
       color: scopeLabel && outList.length ? C.purple : C.blue, values: totSeries, annotate: "latest"}
    ], {yLabel: "Registrations", height: 270});
  }
  // Per-class growth chart (every hourly-tracked section)
  if (tracked.length >= 1) {
    const pal = [C.blue, C.gold, C.purple, C.magenta, C.orange, "#30d158", "#64d2ff", "#ffd60a", "#bf5af2", "#ff6961", "#5ac8fa", "#a8e6cf"];
    add(pn, "h2", `Growth by class (${tracked.length} tracked section${tracked.length === 1 ? "" : "s"})`);
    const series = tracked.map((r, i) => ({
      label: `${r.s} ${r.cat}-${r.sec}${scopeLabel && r.scope !== scopeLabel ? " *" : ""}`,
      color: pal[i % pal.length],
      values: sd[r.n],
      dashed: !!(scopeLabel && r.scope !== scopeLabel),
      annotate: "latest",
    }));
    line(box(pn), dates, series, {yLabel: "Registrations", height: Math.max(290, Math.min(400, 260 + tracked.length * 10))});
    if (hasSplit) add(pn, "p", `* Outside ${scopeLabel} (dashed line).`, "cap");
    const tblRows = tracked.map(r => {
      const vals = sd[r.n], first = vals[0] || 0, last = vals[vals.length - 1] || 0, diff = last - first;
      return {
        c: `${r.s} ${r.cat}-${r.sec}`,
        t: r.title || "",
        sc: scopeLabel ? r.scope : r.s,
        f: first,
        l: last,
        d: diff,
      };
    });
    const cols = [{k: "c", label: "Class"}, {k: "t", label: "Title"}];
    if (scopeLabel) cols.push({k: "sc", label: "Group"});
    cols.push({k: "f", label: fmtDay(dates[0]), num: true}, {k: "l", label: fmtDay(dates[dates.length - 1]), num: true}, {k: "d", label: "Change", num: true, fmt: v => v > 0 ? `+${v}` : String(v)});
    table(pn, tblRows, cols);
  }
  if (untracked.length) {
    const names = untracked.map(r => `${r.s} ${r.cat}-${r.sec}`).join(", ");
    add(pn, "div", `Also teaches ${esc(names)} — read from the daily all-subjects snapshot, so multi-day history is not stored for ${untracked.length === 1 ? "that class" : "those classes"} yet.`, "note");
  }
}

// Pop-up modal for AFISE / College of Business faculty: keeps program counts strictly separate while showing
// ALL classes the instructor teaches across the entire university (matching University Faculty Search totals!).
function scopedFacultyModal(t, d, scopeLabel, scopeTotal, uniTotal, over) {
  const S = a => a.reduce((x, y) => x + (y || 0), 0), grad = x => parseInt(x.cat, 10) >= 500;
  const all = [...d.allRows].sort((a, b) => b.e - a.e);
  const hasOut = d.outRows.length > 0;
  const outE = S(d.outRows.map(r => r.e)), outCap = S(d.outRows.map(r => r.cap));
  const sumHtml = `<span><b>In ${esc(scopeLabel)}:</b> ${fmt(d.xIn.e)} reg (${d.xIn.n} secs)</span>` +
    (hasOut ? `<span><b>Outside:</b> ${fmt(outE)} reg (${d.outRows.length} secs)</span>` : "") +
    `<span><b>All classes total:</b> ${fmt(d.xAll.e)} reg · ${d.xAll.n} secs · ${pctTxt(d.xAll.e, d.xAll.cap)} filled</span>` +
    `<span>${d.subj.join(", ")}</span>`;
  const tabs = [
    ["Summary", pn => {
      twoPeopleNote(pn, d.clash);
      const k = add(pn, "div", "", hasOut ? "kpis k3" : "kpis k2");
      const cards = [
        [`In ${scopeLabel}`, fmt(d.xIn.e), `${d.xIn.n} section${d.xIn.n === 1 ? "" : "s"} · ${scopeTotal ? (d.xIn.e / scopeTotal * 100).toFixed(1) + "% of " + scopeLabel : pctTxt(d.xIn.e, d.xIn.cap) + " filled"}`, "hl"],
        ...(hasOut ? [[`Outside ${scopeLabel}`, fmt(outE), `${d.outRows.length} section${d.outRows.length === 1 ? "" : "s"} (${[...new Set(d.outRows.map(r => r.s))].sort().join(", ")})`, "ph"]] : []),
        ["All classes (university total)", fmt(d.xAll.e), `${d.xAll.n} section${d.xAll.n === 1 ? "" : "s"} · ${pctTxt(d.xAll.e, d.xAll.cap)} of ${fmt(d.xAll.cap)} seats` + (uniTotal ? ` · ${(d.xAll.e / uniTotal * 100).toFixed(1)}% of university` : ""), ""],
      ];
      k.innerHTML = cards.map(([l, v, desc, cls]) => `<div class="kpi${cls ? " " + cls : ""}"><div class="l">${esc(l)}</div><div class="v">${v}</div><div class="d">${esc(desc)}</div></div>`).join("");
      const [pa, pb] = cols2(pn);
      const ps = [...d.subj].sort((a, b) => S(all.filter(x => x.s === b).map(x => x.e)) - S(all.filter(x => x.s === a).map(x => x.e)));
      add(pa, "h2", "Registrations by subject (all classes)");
      hbar(box(pa), ps, ps.map(sj => S(all.filter(x => x.s === sj).map(x => x.e))), {xLabel: "Registrations", rowHeight: 26, colors: ps.map(sj => d.inRows.some(r => r.s === sj) ? C.gold : C.purple)});
      const ug = S(all.filter(x => !grad(x)).map(x => x.e)), gr = S(all.filter(grad).map(x => x.e));
      add(pb, "h2", "Undergraduate and graduate");
      hbar(box(pb), ["Undergraduate", "Graduate"], [ug, gr], {xLabel: "Registrations", rowHeight: 26, colors: [C.blue, C.purple]});
      add(pn, "p", `Gold bars are inside ${scopeLabel}; purple bars are outside ${scopeLabel}. Graduate means course numbers 500 and above.`, "cap");
    }],
    ["Online and in person", pn => {
      formatCharts(pn, all);
      if (!pn.children.length) add(pn, "div", "No format is listed for these classes.", "note");
    }],
    [`Each class (${all.length})`, pn => {
      add(pn, "h2", "Registrations in every class taught");
      hbar(box(pn), all.map(x => `${x.s} ${x.cat}-${x.sec}${x.scope === scopeLabel ? "" : " *"} (${fmt(x.e)}/${fmt(x.cap)})`), all.map(x => x.e),
        {xLabel: "Registrations", rowHeight: 22, colors: all.map(x => x.scope === scopeLabel ? (x.cap && x.e >= x.cap ? C.magenta : C.blue) : C.purple)});
      if (hasOut) add(pn, "p", `* Outside ${scopeLabel} (shown in purple so you can see the instructor's complete university load).`, "cap");
    }],
    ["Class list", pn => {
      table(pn, all.map(x => ({sc: x.scope, c: `${x.s} ${x.cat}`, t: x.title || "", sec: x.sec, comp: x.comp || "", fm: x.mod, m: x.meet || "", e: x.e, cap: x.cap, f: pctTxt(x.e, x.cap)})),
        [{k: "sc", label: "Group"}, {k: "c", label: "Course"}, {k: "t", label: "Title"}, {k: "sec", label: "Sec"}, {k: "comp", label: "Type"}, {k: "fm", label: "Format"}, {k: "m", label: "Meets"}, {k: "e", label: "Enrolled", num: true}, {k: "cap", label: "Seats", num: true}, {k: "f", label: "Filled"}]);
    }],
  ];
  const hasOver = ((t.dates || []).length >= 2 && all.some(r => r.n && (t.sec_daily || {})[r.n])) ||
    (over && over.values && over.dates.length >= 2 && over.values.some(v => v));
  if (hasOver)
    tabs.push(["Over time", pn => renderFacultyOverTime(pn, t, all, scopeLabel, over)]);
  tabModal(`${d.n} · ${t.name}`, sumHtml, tabs, `What classes does ${d.n} teach in ${t.name}, including classes outside ${scopeLabel}?`);
}

// One instructor's charts in a pop-up, in tabs so each part fits the window without scrolling.
// `of` is what the registrations share is measured against; `over` (optional) is {dates, values} for a trend.
function facultyModal(t, f, of, over) {
  const S = a => a.reduce((x, y) => x + (y || 0), 0), grad = x => parseInt(x.cat, 10) >= 500;
  const ms = [...f.rows].sort((a, b) => b.e - a.e);
  const tabs = [
    ["Summary", pn => {
      twoPeopleNote(pn, f.two);
      const k = add(pn, "div", "", "kpis");
      k.innerHTML = [["Registrations", fmt(f.e), `${(f.e / Math.max(of.total, 1) * 100).toFixed(1)}% of ${of.label} ${fmt(of.total)}`], ["Seats still open", fmt(Math.max(f.cap - f.e, 0)), "seats left before sections fill"], ["Seats filled", pctTxt(f.e, f.cap), `${fmt(f.cap)} seats`]]
        .map(([l, v, d]) => `<div class="kpi"><div class="l">${l}</div><div class="v">${v}</div><div class="d">${d}</div></div>`).join("");
      const [pa, pb] = cols2(pn);
      const ps = [...f.subj].sort((a, b) => S(f.rows.filter(x => x.s === b).map(x => x.e)) - S(f.rows.filter(x => x.s === a).map(x => x.e)));
      add(pa, "h2", "Registrations by program");
      hbar(box(pa), ps, ps.map(sj => S(f.rows.filter(x => x.s === sj).map(x => x.e))), {xLabel: "Registrations", rowHeight: 26, colors: ps.map(() => C.gold)});
      const ug = S(f.rows.filter(x => !grad(x)).map(x => x.e)), gr = S(f.rows.filter(grad).map(x => x.e));
      add(pb, "h2", "Undergraduate and graduate");
      hbar(box(pb), ["Undergraduate", "Graduate"], [ug, gr], {xLabel: "Registrations", rowHeight: 26, colors: [C.blue, C.purple]});
      add(pn, "p", "Graduate means course numbers 500 and above.", "cap");
    }],
    ["Online and in person", pn => {
      formatCharts(pn, f.rows);
      if (!pn.children.length) add(pn, "div", "No format is listed for these classes.", "note");
    }],
    [`Each class (${ms.length})`, pn => {
      add(pn, "h2", "Registrations in each class");
      hbar(box(pn), ms.map(x => `${x.s} ${x.cat}-${x.sec} (${fmt(x.e)}/${fmt(x.cap)})`), ms.map(x => x.e), {xLabel: "Registrations", rowHeight: 22, colors: ms.map(x => x.cap && x.e >= x.cap ? C.magenta : C.blue)});
      add(pn, "p", "Each bar is one section, with registrations / seat limit; full sections are pink. Cross-listed sections appear as separate bars.", "cap");
    }],
    ["Class list", pn => {
      table(pn, ms.map(x => ({c: `${x.s} ${x.cat}`, t: x.title || "", sec: x.sec, comp: x.comp || "", fm: x.mod, m: x.meet || "", e: x.e, cap: x.cap, f: pctTxt(x.e, x.cap)})),
        [{k: "c", label: "Course"}, {k: "t", label: "Title"}, {k: "sec", label: "Section"}, {k: "comp", label: "Type"}, {k: "fm", label: "Format"}, {k: "m", label: "Meets"}, {k: "e", label: "Enrolled", num: true}, {k: "cap", label: "Seats", num: true}, {k: "f", label: "Filled"}]);
      add(pn, "p", "Click a column heading to sort.", "cap");
    }],
  ];
  const hasOver = ((t.dates || []).length >= 2 && ms.some(r => r.n && (t.sec_daily || {})[r.n])) ||
    (over && over.values && over.dates.length >= 2 && over.values.some(v => v));
  if (hasOver)
    tabs.push(["Over time", pn => renderFacultyOverTime(pn, t, ms, null, over)]);
  tabModal(`${f.n} · ${t.name}`, `<span><b>${fmt(f.e)}</b> registrations</span><span><b>${f.rows.length}</b> sections</span><span><b>${pctTxt(f.e, f.cap)}</b> of seats filled</span><span>${[...f.subj].sort().join(", ")}</span>`,
    tabs, `What does ${f.n} teach in ${t.name}, and how full are those classes?`);
}

// One subject's changed classes in a pop-up: sections whose registrations, limit or status moved, new ones,
// and ones no longer listed. `when` says which two checks are compared.
function changesModal(t, subj, g, when) {
  const n = g.changed.length + g.added.length + g.removed.length;
  panelModal(`${subj}: what changed · ${t.name}`, `<span>${esc(when)}</span><span><b>${g.changed.length}</b> sections changed</span><span><b>${g.added.length}</b> new</span><span><b>${g.removed.length}</b> no longer listed</span>`, pn => {
    if (!n) { add(pn, "div", `No class in ${subj} changed; its total moved only through sections the comparison could not match.`, "note"); return; }
    if (g.changed.length) { add(pn, "h2", "Sections that changed");
      table(pn, g.changed, [{k: "c", label: "Course"}, {k: "sec", label: "Section"}, {k: "t", label: "Title"}, {k: "b", label: "Before", num: true}, {k: "e", label: "Now", num: true}, {k: "d", label: "Change", num: true, fmt: signed}, {k: "cap", label: "Limit", num: true}, ...(g.changed.some(x => x.st) ? [{k: "st", label: "Status"}] : [])]); }
    if (g.added.length) { add(pn, "h2", "New sections"); table(pn, g.added, [{k: "c", label: "Course"}, {k: "sec", label: "Section"}, {k: "t", label: "Title"}, {k: "e", label: "Enrolled", num: true}, {k: "cap", label: "Limit", num: true}]); }
    if (g.removed.length) { add(pn, "h2", "Sections no longer listed"); table(pn, g.removed, [{k: "c", label: "Course"}, {k: "sec", label: "Section"}, {k: "t", label: "Title"}, {k: "e", label: "Enrolled", num: true}, {k: "cap", label: "Limit", num: true}]); }
  }, `What changed in ${subj} enrollment in ${t.name} since the last check, and which classes gained or lost students?`);
}
// A table of subjects that changed; each row opens that subject's changed classes
function changedSubjectsTable(p, rows, open, extraCols = []) {
  const wrap = h("div", {class: "tbl tbl-compact"}); p.appendChild(wrap);
  const cols = [["s", "Subject"], ["b", "Before"], ["e", "Now"], ["d", "Change"], ...extraCols, ["k", "Classes changed"]];
  wrap.innerHTML = `<table class="ut"><thead><tr>${cols.map(([k, l]) => `<th class="${k === "s" || k === "note" ? "t" : "n"}">${l}</th>`).join("")}</tr></thead><tbody>` +
    rows.map(r => `<tr data-s="${esc(r.s)}" title="Click to see which ${esc(r.s)} classes changed"><td class="t"><a class="subj">${esc(r.s)}</a></td>` +
      cols.slice(1).map(([k]) => `<td class="${k === "note" ? "t" : "n"}">${k === "d" || k === "dc" ? `<span style="color:${(r[k] || 0) >= 0 ? "#78a9ff" : "#ff832b"}">${signed(r[k] || 0)}</span>` : k === "k" ? (r.k ? `<a class="subj">${r.k} →</a>` : "–") : (r[k] == null ? "" : typeof r[k] === "number" ? fmt(r[k]) : esc(r[k]))}</td>`).join("") + "</tr>").join("") + "</tbody></table>";
  wrap.querySelectorAll("tbody tr").forEach(tr => tr.onclick = () => open(tr.dataset.s));
}

// A general pop-up: fixed top (title, summary, Close) and a scrolling body that fill(body) draws into
function panelModal(title, sumHtml, fill, question) {
  document.querySelector(".modal-bg")?.remove();
  const bg = h("div", {class: "modal-bg"}), m = h("div", {class: "modal", role: "dialog", "aria-modal": "true"});
  bg.appendChild(m); document.body.appendChild(bg);
  const close = () => { bg.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = e => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey); bg.onclick = e => { if (e.target === bg) close(); };
  m.innerHTML = `<div class="mtop"><div class="mh"><h2>${esc(title)}</h2><div class="mh-r">${question ? askBtn(question) : ""}<button class="mx" aria-label="Close">✕ Close</button></div></div>` +
    (sumHtml ? `<div class="msum">${sumHtml}</div>` : "") + `</div><div class="mbody"></div>`;
  m.querySelector(".mx").onclick = close; m.querySelector(".mx").focus();
  fill(m.querySelector(".mbody"));
}
// A pop-up whose contents sit in tabs under the fixed top (title, summary, Close), so each part fits the
// window without scrolling. tabs: [[label, fill(pane)], ...]; a tab is drawn the first time it opens, so its
// charts are measured while they show. Left and right arrow keys move between tabs.
function tabModal(title, sumHtml, tabs, question) {
  panelModal(title, sumHtml, () => {}, question);
  const m = document.querySelector(".modal-bg .modal"), top = m.querySelector(".mtop"), body = m.querySelector(".mbody");
  m.classList.add("tabbed");
  const bar = h("div", {class: "mtabs", role: "tablist"}); top.appendChild(bar);
  const panes = tabs.map(() => { const d = h("div", {class: "mpane", role: "tabpanel"}); body.appendChild(d); return d; });
  const btns = tabs.map(([label], i) => { const b = h("div", {class: "tab", role: "tab", tabindex: "0"}, esc(label));
    b.onclick = () => show(i); b.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); show(i); }
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") { const j = (i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length; show(j); btns[j].focus(); } };
    bar.appendChild(b); return b; });
  const show = i => {
    panes.forEach((pn, j) => pn.classList.toggle("on", i === j));
    btns.forEach((b, j) => { b.classList.toggle("on", i === j); b.setAttribute("aria-selected", i === j ? "true" : "false"); });
    if (!panes[i].dataset.done) { tabs[i][1](panes[i]); panes[i].dataset.done = 1; }
    body.scrollTop = 0;
  };
  show(0);
}

function T() { return DATA.terms.find(t => t.name === state.term) || DATA.terms[0]; }
// While a College page borrows a department page (Courses, Schedule, Rooms, All sections), SCOPE says
// which sections and programs it covers; otherwise these pages show the selected AFISE subjects.
let SCOPE = null;
function afiseSections(t) { return SCOPE ? SCOPE.secs(t) : t.sections.filter(s => state.subjects.includes(s.s)); }
const ORDER = () => SCOPE ? SCOPE.codes() : Object.keys(DATA.subjects);
function totals(secs) {
  const e = sum(secs.map(s => s.e)), cap = sum(secs.map(s => s.cap));
  return {enrolled: e, capacity: cap, fill: cap ? e / cap : null, sections: secs.length,
    courses: new Set(secs.map(s => s.c)).size, open: secs.filter(s => s.st === "Open").length,
    closed: secs.filter(s => s.st === "Closed").length, waitlist: secs.filter(s => s.st === "Wait List").length};
}
function bySubject(secs, order) {
  const out = {}; for (const s of secs) { const o = out[s.s] || (out[s.s] = {enrolled: 0, capacity: 0, sections: 0, courses: new Set(), ch: 0});
    o.enrolled += s.e || 0; o.capacity += s.cap || 0; o.sections++; o.courses.add(s.c); o.ch += (s.e || 0) * (s.u || 3); }
  const keys = (order || Object.keys(out)).filter(k => out[k]);
  return keys.map(k => ({s: k, ...out[k], courses: out[k].courses.size, fill: out[k].capacity ? out[k].enrolled / out[k].capacity : null}));
}
function byCourse(secs) {
  const out = {}; for (const s of secs) { const o = out[s.c] || (out[s.c] = {c: s.c, s: s.s, t: s.t, enrolled: 0, capacity: 0, sections: 0});
    o.enrolled += s.e || 0; o.capacity += s.cap || 0; o.sections++; }
  return Object.values(out).map(o => ({...o, fill: o.capacity ? o.enrolled / o.capacity : null}));
}
function seriesFor(t, subjects, key = "e") {
  return subjects.filter(s => t.subj[s]).map(s => ({s, v: t.subj[s][key]}));
}

// Sub-tabs inside a page, so a long page shows one part at a time. tabs: [[label, fill(pane)], ...]; a part is
// drawn the first time it opens, and the page remembers the open part (key) when it is redrawn.
const SUBTAB = {};
function subTabs(p, key, tabs) {
  const bar = add(p, "div", "", "mtabs subtabs"); bar.setAttribute("role", "tablist");
  const panes = tabs.map(() => { const d = h("div", {class: "mpane", role: "tabpanel"}); p.appendChild(d); return d; });
  const btns = tabs.map(([label], i) => { const b = h("div", {class: "tab", role: "tab", tabindex: "0"}, esc(label));
    b.onclick = () => show(i); b.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); show(i); }
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") { const j = (i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length; show(j); btns[j].focus(); } };
    bar.appendChild(b); return b; });
  const show = i => {
    SUBTAB[key] = i;
    panes.forEach((pn, j) => pn.classList.toggle("on", i === j));
    btns.forEach((b, j) => { b.classList.toggle("on", i === j); b.setAttribute("aria-selected", i === j ? "true" : "false"); });
    if (!panes[i].dataset.done) { tabs[i][1](panes[i]); panes[i].dataset.done = 1; }
    panes[i].querySelectorAll("iframe.chart").forEach(f => { const par = f.parentElement; if (par && par.tagName === "DIV" && !par.className && par.children.length === 1 && !par.closest(".cols > div")) par.classList.add("chart-card"); });
  };
  show(Math.min(SUBTAB[key] || 0, tabs.length - 1));
}

// ---------- up or down against the previous fall or spring semester ----------
// Green ▲ when ahead, red ▼ when behind, with the count and the percent, against that semester's latest
// (usually final) count. `what` is "registrations" or "seats".
const termKey = n => { const m = /(Winter|Spring|Summer|Fall) (\d{4})/.exec(n) || []; return (+m[2] || 0) * 10 + ({Winter: 1, Spring: 2, Summer: 3, Fall: 4}[m[1]] || 0); };
function prevMainTerm(t, has) {
  if (!/Spring|Fall/.test(t.name)) return null;
  return DATA.terms.filter(x => x.name !== t.name && /Spring|Fall/.test(x.name) && termKey(x.name) < termKey(t.name) && has(x))
    .sort((a, b) => termKey(b.name) - termKey(a.name))[0] || null;
}
const uniCourses = (t, keep) => Object.entries(t.uni_secs || {}).filter(([s]) => !keep || keep(s)).reduce((n, [, list]) => n + new Set(list.map(x => x[0])).size, 0);
function vsHtml(now, re, ref, refDate, what) {
  const dd = now - re, pc = re ? Math.abs(dd) / re * 100 : 0, up = dd >= 0;
  const rEnd = (ref.info || {}).last_class_day || "", fin = rEnd && String(refDate) >= rEnd ? "final" : "latest";
  const one = {seats: "seat", sections: "section", courses: "course", "credit hours": "credit hour", "timed sections": "timed section"}[what];   // registrations keep "ahead of" / "behind"
  if (!dd) return `<div class="vs same">= Same as ${esc(ref.name)}</div><div class="d">${esc(ref.name)}'s ${fin} ${one ? one + " count" : "count"}: ${fmt(re)}</div>`;
  return `<div class="vs ${up ? "up" : "down"}" title="${fmt(now)} ${what} now vs ${fmt(re)} in ${esc(ref.name)} (its latest count, ${esc(refDate)})">` +
    `${up ? "▲" : "▼"} ${fmt(Math.abs(dd))} ${one ? `${up ? "more" : "fewer"} ${Math.abs(dd) === 1 ? one : what} than` : (up ? "ahead of" : "behind")} ${esc(ref.name)} (${pc.toFixed(1)}%)</div>` +
    `<div class="d">${esc(ref.name)}'s ${fin} ${one ? one + " count" : "count"}: ${fmt(re)}</div>`;
}

// Registrations and credit hours, for the university and a group, on a semester's latest all-subjects count
function afiseVals(x, sel) {
  const u = x.uni; if (!u || !u.dates.length) return null;
  const k = u.dates.length - 1, all6 = sel.length === AFISE_CODES.length;
  const one = (by, whole) => all6 || !by || !sel.every(s => by[s]) ? (whole || [])[k] : sum(sel.map(s => by[s][k] || 0));
  return {date: u.dates[k], ue: u.university[k], ae: one(u.e_by, u.afise), uc: u.uni_ch ? u.uni_ch[k] : null, ac: one(u.ch_by, u.afise_ch)};
}
function cobVals(x, sel) {
  const u = cobUni(x, sel); if (!u) return null; const k = u.dates.length - 1;
  return {date: u.dates[k], ue: u.tot_e[k], ae: u.e[k], uc: u.tot_ch ? u.tot_ch[k] : null, ac: u.ch[k]};
}
// The ▲/▼ lines for the four number boxes of a Share of the university tab
function valsVs(t, valsOf) {
  const now = valsOf(t), ref = prevMainTerm(t, x => valsOf(x) != null);
  if (!now || !ref) return {};
  const r = valsOf(ref), v = (a, b, what) => a == null || b == null ? "" : vsHtml(Math.round(a), Math.round(b), ref, r.date, what);
  return {ue: v(now.ue, r.ue, "registrations"), ae: v(now.ae, r.ae, "registrations"), uc: v(now.uc, r.uc, "credit hours"), ac: v(now.ac, r.ac, "credit hours")};
}
// A department's or college's share of the university against the previous fall or spring semester, in points
function shareVs(t, shareOf) {
  const ref = prevMainTerm(t, x => shareOf(x) != null); if (!ref) return ["", ""];
  const prev = shareOf(ref), cur = shareOf(t) || [null, null];
  return prev.map((pv, j) => { const now = cur[j];
    if (pv == null || now == null) return "";
    const d = now - pv, up = d > 0;
    if (Math.abs(d) < 0.05) return `<div class="vs same">= Same share as ${esc(ref.name)} (${pv.toFixed(1)}%)</div>`;
    return `<div class="vs ${up ? "up" : "down"}" title="${now.toFixed(1)}% now vs ${pv.toFixed(1)}% in ${esc(ref.name)} (its latest all-subjects count)">` +
      `${up ? "▲" : "▼"} ${Math.abs(d).toFixed(1)} points ${up ? "higher" : "lower"} than ${esc(ref.name)} (${pv.toFixed(1)}%)</div>`;
  });
}
// AFISE's share of university registrations and credit hours on a semester's latest all-subjects count
function afiseShares(x, sel) {
  const u = x.uni; if (!u || !u.dates.length) return null;
  const k = u.dates.length - 1, all6 = sel.length === AFISE_CODES.length;
  const one = (by, whole) => all6 || !by || !sel.every(s => by[s]) ? (whole || [])[k] : sum(sel.map(s => by[s][k] || 0));
  const e = one(u.e_by, u.afise), ch = one(u.ch_by, u.afise_ch);
  return [u.university[k] ? e / u.university[k] * 100 : null, u.uni_ch && u.uni_ch[k] && ch != null ? ch / u.uni_ch[k] * 100 : null];
}
function cobShares(x, sel) {
  const u = cobUni(x, sel); if (!u) return null; const k = u.dates.length - 1;
  return [u.tot_e[k] ? u.e[k] / u.tot_e[k] * 100 : null, u.tot_ch && u.tot_ch[k] ? u.ch[k] / u.tot_ch[k] * 100 : null];
}

// One short colored change, like "▼ 650 registrations (36.8%)", for the department and college tiles
function chgChip(now, was, noun, one, pctToo = true) {
  if (now == null || was == null) return "";
  const d = Math.round(now - was), cls = d > 0 ? "up" : d < 0 ? "down" : "same";
  const word = Math.abs(d) === 1 ? one : noun, pc = was ? ` (${(Math.abs(d) / was * 100).toFixed(1)}%)` : "";
  return `<span class="vs ${cls}">${d > 0 ? "▲" : d < 0 ? "▼" : "="} ${d ? fmt(Math.abs(d)) + " " + word + (pctToo ? pc : "") : "same " + noun}</span>`;
}
function shareChip(now, was) {
  if (now == null || was == null) return "";
  const d = now - was, cls = Math.abs(d) < 0.05 ? "same" : d > 0 ? "up" : "down";
  return `<span class="vs ${cls}">${cls === "same" ? "= same share" : `${d > 0 ? "▲" : "▼"} ${Math.abs(d).toFixed(1)} points of share`}</span>`;
}
// A colored change since the previous all-subjects collection day, like the University registrations tile has
function dayChg(t, codes) {
  const uh = t.uni_hist; if (!uh) return "";
  const k = uh.dates.length - 1;
  if (k < 1 || uh.dates[k - 1] < FULL_COUNT_DAY) return "";
  const S = (by, i) => sum(codes.map(c => ((by[c] || [])[i]) || 0));
  return `<span class="chg">Since ${esc(fmtDay(uh.dates[k - 1]))}: ${chgChip(S(uh.e, k), S(uh.e, k - 1), "registrations", "registration", false)} · ${chgChip(S(uh.sec || {}, k), S(uh.sec || {}, k - 1), "sections", "section", false)}</span>`;
}
// A count's change since the last check as a colored arrow, for a tile's small line
function sinceH(d, rest) {
  const cls = d > 0 ? "up" : d < 0 ? "down" : "same";
  return {h: `<span class="vs ${cls}">${d > 0 ? "▲" : d < 0 ? "▼" : "="} ${d ? fmt(Math.abs(Math.round(d))) : "no change"}</span> ${esc(rest)}`};
}
const chgLine = (ref, chips) => ref && chips.some(Boolean) ? `<span class="chg">vs ${esc(ref.name)}: ${chips.filter(Boolean).join(" · ")}</span>` : "";

function colChg(t, codes) {
  const ref = prevMainTerm(t, y => y.uni_hist && y.uni_hist.dates.length && y.uni_subj); if (!ref || !t.uni_subj) return "";
  const nv = cobVals(t, codes), rv = cobVals(ref, codes), rows = x => (x.uni_subj.rows || []).filter(r => codes.includes(r[0]));
  const secN = sum(rows(t).map(r => r[1])), secR = sum(rows(ref).map(r => r[1])), capN = sum(rows(t).map(r => r[3])), capR = sum(rows(ref).map(r => r[3]));
  const sn = cobShares(t, codes), sp = cobShares(ref, codes);
  return chgLine(ref, [nv && rv ? chgChip(nv.ae, rv.ae, "registrations", "registration") : "", chgChip(secN, secR, "sections", "section", false),
    chgChip(capN, capR, "seats", "seat"), sn && sp ? shareChip(sn[0], sp[0]) : ""]);
}
// ---------- College of Business ----------
// Its programs are every AFISE subject plus MGMT, MKTG, HURD and PUAD. A program the hourly collection reads
// comes from it (status, rooms, format); the others come from the all-subjects collection until it reads them.
const COB = "College of Business";
const COB_CODES = (DATA.colleges || {})[COB] || [];
const progName = s => (DATA.college_names || {})[s] || DATA.subjects[s] || (DATA.extra || {})[s] || "";
function cobSel() { return COB_CODES.filter(s => state.cob.includes(s)); }
function cobLabel(sel) { return sel.length === COB_CODES.length ? COB : `${COB} (${sel.join(", ") || "none"})`; }
function cobAll(t) { const c = t.college || {secs: [], src: {}};
  return [...t.sections.filter(x => COB_CODES.includes(x.s) && (c.src[x.s] || "hourly") === "hourly"), ...(c.secs || [])]; }
function cobSections(t) { return cobAll(t).filter(x => state.cob.includes(x.s)); }
// One program's classes in the format of the class pop-up
function cobSecs(t, subj) { return cobAll(t).filter(x => x.s === subj).map(x => [x.cat, x.t, x.sec, x.st, x.m, x.e, x.cap, x.ins2]); }
// Selected programs still read from the all-subjects collection, and a note saying what that means
function cobFallback(t) { const src = (t.college || {}).src || {}; return cobSel().filter(s => src[s] === "university"); }
function cobNote(t) {
  const fb = cobFallback(t); if (!fb.length) return "";
  return `${fb.join(", ")} ${fb.length === 1 ? "comes" : "come"} from the all-subjects collection (${esc(t.uni_secs_date || "latest")}) until the hourly collection reads ${fb.length === 1 ? "it" : "them"}: open or closed is worked out from seats taken against the limit, and rooms and wait lists are not read yet. The AFISE programs come from the hourly collection.`;
}
// The college's registrations and credit hours on each all-subjects collection day, with the university's totals
function cobUni(t, sel) {
  const uh = t.uni_hist; if (!uh || !uh.dates.length) return null;
  const S = (by, i) => sum(sel.map(s => ((by[s] || [])[i]) || 0));
  return {dates: uh.dates, e: uh.dates.map((_, i) => S(uh.e, i)), ch: uh.dates.map((_, i) => S(uh.ch || {}, i)),
          tot_e: uh.tot_e, tot_ch: uh.tot_ch, capped: uh.capped || {}};
}
// Days before Dec 25, 2026 read only the first 50 results of a subject, so a program may be undercounted then
function cobCapped(u, sel) { return u ? u.dates.filter(d => (u.capped[d] || []).some(s => sel.includes(s))) : []; }
// College pages that reuse a department page (Courses, Schedule, Rooms, All sections) over the college's programs
const COB_SCOPE = {secs: t => cobSections(t), codes: () => cobSel()};
const scoped = name => p => {
  const note = cobNote(T()); if (note) add(p, "div", note, "note");
  const was = SCOPE; SCOPE = COB_SCOPE; try { RENDER[name](p); } finally { SCOPE = was; }
};
// The headline numbers above every College of Business page
function renderCollegeHeader(t) {
  const sel = cobSel(), secs = cobSections(t), tot = totals(secs), lab = cobLabel(sel);
  const prevRows = Object.values((t.college || {}).prev || {}).filter(v => sel.includes((v[3] || "").split(" ")[0]));
  const pe = sum(prevRows.map(v => v[0]));
  const u = cobUni(t, sel), k = u ? u.dates.length - 1 : -1;
  const sh = k >= 0 && u.tot_e[k] ? u.e[k] / u.tot_e[k] * 100 : null;
  // Up or down against the previous fall or spring semester, as on the university cards (all-subjects counts)
  let vs = "", vsSeats = "", vsSecs = "", vsCourses = "";
  const ref = k < 0 ? null : prevMainTerm(t, x => x.uni_hist && x.uni_hist.dates.length);
  if (ref) {
    const ru = cobUni(ref, sel), rk = ru.dates.length - 1;
    vs = vsHtml(u.e[k], ru.e[rk], ref, ru.dates[rk], "registrations");
    const capOf = x => sum(((x.uni_subj || {}).rows || []).filter(r => sel.includes(r[0])).map(r => r[3]));
    if (t.uni_subj && ref.uni_subj) {
      const secOf = x => sum(((x.uni_subj || {}).rows || []).filter(r => sel.includes(r[0])).map(r => r[1]));
      vsSeats = vsHtml(capOf(t), capOf(ref), ref, ref.uni_subj.date, "seats");
      vsSecs = vsHtml(secOf(t), secOf(ref), ref, ref.uni_subj.date, "sections");
    }
    if (t.uni_secs && ref.uni_secs) vsCourses = vsHtml(uniCourses(t, s => sel.includes(s)), uniCourses(ref, s => sel.includes(s)), ref, ref.uni_secs_date || (ref.uni_subj || {}).date || "", "courses");
  }
  document.getElementById("ckpis").innerHTML = [
    [`${lab} registrations`, fmt(tot.enrolled), prevRows.length ? sinceH(tot.enrolled - pe, "since the last check") : "First collection", vs],
    ["Seats filled", pct(tot.fill), `${fmt(tot.capacity)} seats in total`, vsSeats],
    ["Sections", tot.sections, `${tot.open} open, ${tot.closed} closed, ${tot.waitlist} wait list`, vsSecs],
    ["Courses", tot.courses, `${bySubject(secs).length} programs` + (sh == null ? "" : ` · ${sh.toFixed(1)}% of university registrations`), vsCourses],
  ].map(([l, v, d, extra]) => `<div class="kpi hl"><div class="l">${esc(l)}</div><div class="v">${v}</div><div class="d">${d && d.h ? d.h : esc(d)}</div>${extra || ""}</div>`).join("");
  const subj = bySubject(secs, sel).sort((a, b) => b.enrolled - a.enrolled);
  const parts = [`As of ${fmtDay(t.latest)}, ${fmt(tot.enrolled)} seats are taken in the ${lab} in ${t.name} across ${tot.sections} sections, filling ${pct(tot.fill)} of ${fmt(tot.capacity)} seats.`];
  if (sh != null) parts.push(`On the ${u.dates[k]} all-subjects collection the college has ${sh.toFixed(1)}% of the university's registrations` + (u.tot_ch && u.tot_ch[k] ? ` and ${(u.ch[k] / u.tot_ch[k] * 100).toFixed(1)}% of its credit hours.` : "."));
  if (subj.length) {
    parts.push("By program, " + subj.map(r => `${r.s} has ${fmt(r.enrolled)}`).join(", ") + ` registrations. ${subj[0].s} has the most.`);
    const fullest = subj.filter(r => r.fill != null).sort((a, b) => b.fill - a.fill)[0];
    if (fullest) parts.push(`${fullest.s} is the fullest program at ${pct(fullest.fill)} of its seats.`);
    const top = byCourse(secs).sort((a, b) => b.enrolled - a.enrolled)[0];
    if (top) parts.push(`The largest course is ${top.c} (${top.t}) with ${fmt(top.enrolled)} registrations.`);
    const full = secs.filter(s => s.cap && s.e >= s.cap).length;
    if (full) parts.push(`${full} section${full === 1 ? " is" : "s are"} full.`);
  }
  CINSIGHT.textContent = parts.join(" ");
}

// ---------- header ----------
const DEPTBOX = document.getElementById("deptbox"), COLBOX = document.getElementById("colbox"),
  INSIGHT = document.getElementById("insight"), CINSIGHT = document.getElementById("cinsight");
function renderHeader() {
  const t = T(), secs = afiseSections(t), tot = totals(secs);
  const prevSecs = Object.entries(t.prev_sections || {}).map(([n, v]) => ({n, e: v[0], cap: v[1], st: v[2], c: v[3], s: (v[3] || "").split(" ")[0]}))
    .filter(s => state.subjects.includes(s.s));
  const pt = t.prev ? totals(prevSecs) : null;
  // Up or down against the previous fall or spring semester's latest hourly collection, selected subjects only
  const aref = prevMainTerm(t, x => (x.sections || []).some(s => state.subjects.includes(s.s)));
  let avs = "", avsSeats = "", avsSecs = "", avsCourses = "";
  if (aref) {
    const rt = totals(aref.sections.filter(s => state.subjects.includes(s.s)));
    avs = vsHtml(tot.enrolled, rt.enrolled, aref, aref.latest, "registrations");
    avsSeats = vsHtml(tot.capacity, rt.capacity, aref, aref.latest, "seats");
    avsSecs = vsHtml(tot.sections, rt.sections, aref, aref.latest, "sections");
    avsCourses = vsHtml(tot.courses, rt.courses, aref, aref.latest, "courses");
  }
  document.getElementById("kpis").innerHTML = [
    ["AFISE registrations", fmt(tot.enrolled), pt ? sinceH(tot.enrolled - pt.enrolled, `since ${fmtDay(t.prev)}`) : "First collection", avs],
    ["AFISE seats filled", pct(tot.fill), `${fmt(tot.capacity)} seats in total`, avsSeats],
    ["AFISE sections", tot.sections, `${tot.open} open, ${tot.closed} closed, ${tot.waitlist} wait list`, avsSecs],
    ["AFISE courses", tot.courses, `${bySubject(secs).length} subjects`, avsCourses],
  ].map(([l, v, d, extra]) => `<div class="kpi hl"><div class="l">${l}</div><div class="v">${v}</div><div class="d">${d && d.h ? d.h : esc(d)}</div>${extra || ""}</div>`).join("");
  // The second row: the whole university, from the latest all-subjects collection
  const uk = document.getElementById("ukpis"), us = t.uni_subj;
  if (us && us.rows.length) {
    const ur = us.rows, ue = sum(ur.map(r => r[2])), ucap = sum(ur.map(r => r[3])), usec = sum(ur.map(r => r[1]));
    const ucourses = Object.values(t.uni_secs || {}).reduce((n, list) => n + new Set(list.map(x => x[0])).size, 0);
    // Compared with the previous fall or spring semester (its latest, usually final, count): registrations and seats
    const ref = prevMainTerm(t, x => x.uni_subj && x.uni_subj.rows.length);
    let vs = "", vsSeats = "", vsSecs = "", vsCourses = "";
    if (ref) {
      vs = vsHtml(ue, sum(ref.uni_subj.rows.map(r => r[2])), ref, ref.uni_subj.date, "registrations");
      vsSeats = vsHtml(ucap, sum(ref.uni_subj.rows.map(r => r[3])), ref, ref.uni_subj.date, "seats");
      vsSecs = vsHtml(usec, sum(ref.uni_subj.rows.map(r => r[1])), ref, ref.uni_subj.date, "sections");
      if (ucourses && ref.uni_secs) vsCourses = vsHtml(ucourses, uniCourses(ref), ref, ref.uni_secs_date || ref.uni_subj.date, "courses");
    }
    const cobTotE = totals(cobAll(t)).enrolled;
    const phSecs = t.sections.filter(s => DATA.extra && DATA.extra[s.s]), phE = sum(phSecs.map(s => s.e));
    const cobShareTxt = ` · College of Business: ${(cobTotE / Math.max(ue, 1) * 100).toFixed(1)}% (${fmt(cobTotE)} reg)`;
    uk.innerHTML = [
      ["University registrations", fmt(ue), uniChangeH(t, cobShareTxt), vs],
      ["University seats filled", pct(ue / Math.max(ucap, 1)), `${fmt(ucap)} seats in total`, vsSeats],
      ["University sections", fmt(usec), `${fmt(Math.round(sum(ur.map(r => r[4]))))} credit hours`, vsSecs],
      ["University courses", ucourses ? fmt(ucourses) : "–", `${ur.length} subject areas` + (phE ? ` · PHIS/PHIT: ${fmt(phE)} sep.` : ""), vsCourses],
    ].map(([l, v, d, extra]) => `<div class="kpi"><div class="l">${l}</div><div class="v">${v}</div><div class="d">${d && d.h ? d.h : esc(d)}</div>${extra || ""}</div>`).join("");
    uk.style.display = "";
  } else uk.style.display = "none";
  const subj = bySubject(secs, Object.keys(DATA.subjects)).sort((a, b) => b.enrolled - a.enrolled);
  const parts = [`As of ${fmtDay(t.latest)}, ${fmt(tot.enrolled)} seats are taken in ${t.name} across ${tot.sections} sections, filling ${pct(tot.fill)} of ${fmt(tot.capacity)} seats.`];
  if (subj.length) {
    parts.push("By subject, " + subj.map(r => `${r.s} has ${fmt(r.enrolled)} registrations (${pct(r.enrolled / Math.max(tot.enrolled, 1))} of seats)`).join(", ") + `. ${subj[0].s} has the most registrations.`);
    const fullest = subj.filter(r => r.fill != null).sort((a, b) => b.fill - a.fill)[0];
    if (fullest) parts.push(`${fullest.s} is the fullest subject at ${pct(fullest.fill)} of its seats.`);
    const top = byCourse(secs).sort((a, b) => b.enrolled - a.enrolled)[0];
    if (top) parts.push(`The largest course is ${top.c} (${top.t}) with ${fmt(top.enrolled)} registrations.`);
    const full = secs.filter(s => s.cap && s.e >= s.cap).length;
    if (full) parts.push(`${full} section${full === 1 ? " is" : "s are"} full.`);
  }
  INSIGHT.textContent = parts.join(" ");
  const info = t.info || {};
  const waitTxt = DATA.waiting.length ? `Not posted yet: ${DATA.waiting.join(", ")}` : "";
  document.getElementById("meta").innerHTML = [
    info.first_class_day ? `<span class="mpill">Classes <b>${esc(shortDay(info.first_class_day))} – ${esc(shortDay(info.last_class_day))}</b></span>` : "",
    `<span class="mpill">Updated <b>${esc(fmtDay(t.latest))}</b></span>`,
    waitTxt ? `<span class="mpill wait" title="${esc(waitTxt)}">${DATA.waiting.length} upcoming term${DATA.waiting.length === 1 ? "" : "s"} waiting</span>` : "",
  ].filter(Boolean).join("");
  renderCollegeHeader(t);
}

// A tile per subject, sized by its registrations or credit hours, darker blue when its seats are fuller; a click
// opens the subject's classes. rows: [{s, e, ch, f (percent filled), sec, rs, cs (percent shares)}]
function subjectMap(p, rows, shareOf, noun, more = "") {
  add(p, "p", `Every ${noun} is a tile, sized by its share of ${shareOf} (the percent on each tile). Darker blue means a ${noun}'s seats are fuller. Hover a tile for its numbers; <b>click it to open its classes.</b>${more}`, "cap");
  const tg = add(p, "div", "", "cap"); let tmKey = state.tmKey || "e";
  const tmBox = box(p);
  const drawTM = () => {
    tmBox.innerHTML = "";
    tg.innerHTML = "Size tiles by " + [["e", "Registrations"], ["ch", "Credit hours"]].map(([k, l]) => `<label style="margin-right:12px"><input type="radio" name="tmk${noun}" value="${k}" ${tmKey === k ? "checked" : ""}> ${l}</label>`).join("");
    tg.querySelectorAll("input").forEach(i => i.onchange = () => { tmKey = state.tmKey = i.value; drawTM(); });
    chart(tmBox, "treemap", {unit: tmKey === "e" ? "registrations" : "credit hours", fmt: ",.0f", shareOf,
      items: rows.map(r => ({label: r.s, key: r.s, value: r[tmKey], share: tmKey === "e" ? r.rs : r.cs, color: d3color(r.f),
        note: `${r.sec} sections · ${r.f == null ? "–" : Math.round(r.f) + "%"} of seats filled`}))}, 400);
  };
  drawTM();
  // every map holds subject codes, so one handler serves them all: the subject's classes from the all-subjects collection
  PICK = key => { const t = T(), u = t.uni_subj, r = u && u.rows.find(x => x[0] === key);
    const one = r ? {s: r[0], sec: r[1], e: r[2], cap: r[3], ch: Math.round(r[4]), f: r[5], rs: r[6], cs: r[7]} : rows.find(x => x.s === key);
    if (one) subjectModal(t, key, one, null); };
}
// AFISE or college subjects as map rows, with shares of their own total
function mapRows(subj) {
  const te = sum(subj.map(r => r.enrolled)) || 1, tc = sum(subj.map(r => r.ch)) || 1;
  return subj.map(r => ({s: r.s, e: r.enrolled, ch: Math.round(r.ch), f: r.fill == null ? null : r.fill * 100, sec: r.sections,
    rs: r.enrolled / te * 100, cs: r.ch / tc * 100}));
}

function regChangeCharts(p, dates, totals, label, opts = {}) {
  if (!dates || dates.length < 2) {
    add(p, "p", `${label} registration change appears once at least two days have been collected this semester.`, "cap");
    return;
  }
  const vals = totals.map(v => Math.round(v || 0));
  const net = vals[vals.length - 1] - vals[0];
  const dDates = dates.slice(1).map(shortDay);
  const deltas = vals.slice(1).map((v, i) => v - vals[i]);
  add(p, "p", `<b>${esc(label)}:</b> ${fmt(vals[0])} (${shortDay(dates[0])}) → ${fmt(vals[vals.length - 1])} (${shortDay(dates[dates.length - 1])}) · net change <b>${signed(net)}</b> across ${dates.length} collected days.`, "cap");
  if (opts.note) add(p, "p", opts.note, "cap");
  const [c1, c2] = cols2(p);
  add(c1, "h3", `${label} registrations over time`);
  line(box(c1), dates, [{label, color: opts.color || C.blue, values: vals, annotate: "latest"}], {yLabel: "Registrations", height: 260});
  add(c2, "h3", `Daily change (${label})`);
  hbar(box(c2), dDates, deltas, {signed: true, colors: deltas.map(d => d >= 0 ? C.blue : C.orange), xLabel: "Change in registrations", rowHeight: Math.max(18, Math.min(26, Math.round(240 / Math.max(dDates.length, 1))))});
}

// ---------- tabs ----------
const RENDER = {
  "Overview"(p) {
    const t = T(), secs = afiseSections(t), subj = bySubject(secs, Object.keys(DATA.subjects));
    const sel = selAfise(), lab = afiseLabel(sel), all6 = sel.length === AFISE_CODES.length;
    const u = t.uni;
    let shareTrend = null;
    if (u) {
      const pick = (by, whole) => by && sel.every(s => by[s]) ? u.dates.map((_, i) => sum(sel.map(s => by[s][i] || 0))) : whole;
      const ae = all6 ? u.afise : pick(u.e_by, u.afise), ach = all6 ? u.afise_ch : pick(u.ch_by, u.afise_ch);
      const sh = u.dates.map((_, i) => u.university[i] ? ae[i] / u.university[i] * 100 : null);
      const chs = u.uni_ch ? u.dates.map((_, i) => u.uni_ch[i] && ach[i] != null ? ach[i] / u.uni_ch[i] * 100 : null) : null;
      if (u.dates.length >= 2) shareTrend = q => {
        line(box(q), u.dates, [{label: "Share of registrations", color: C.gold, values: sh},
          ...(chs && chs.some(v => v != null) ? [{label: "Share of credit hours", color: C.magenta, values: chs}] : [])],
          {yLabel: `${lab} share of the university`, fmt: ".1f", suffix: "%", height: 260});
        const uh = t.uni_hist, capDays = uh ? uh.dates.filter(d => (uh.capped[d] || []).length) : [];
        if (capDays.length) add(q, "p", `Collections before ${FULL_COUNT_DAY} (${capDays.join(", ")}) read only the first 50 results of some subjects, so a jump on ${FULL_COUNT_DAY} reflects a fuller count.`, "cap");
      };
    }
    subTabs(p, "afise-overview", [["Summary", p => { INSIGHT.classList.add("sum"); p.appendChild(INSIGHT); }],
    ["Share of the university", p => {
    add(p, "h2", "AFISE within the whole university");
    if (!u) { add(p, "p", "University-wide registrations are collected every hour; they will appear here after the first collection for this semester.", "cap");
}
    else {
      const k = u.dates.length - 1;
      const pick = (by, whole) => by && sel.every(s => by[s]) ? u.dates.map((_, i) => sum(sel.map(s => by[s][i] || 0))) : whole;
      const ae = all6 ? u.afise : pick(u.e_by, u.afise), ach = all6 ? u.afise_ch : pick(u.ch_by, u.afise_ch);
      const sh = u.dates.map((_, i) => u.university[i] ? ae[i] / u.university[i] * 100 : null);
      const chs = u.uni_ch ? u.dates.map((_, i) => u.uni_ch[i] && ach[i] != null ? ach[i] / u.uni_ch[i] * 100 : null) : null;
      const [ca, cb] = cols2(p), [vsE, vsC] = shareVs(t, x => afiseShares(x, sel)), vv = valsVs(t, x => afiseVals(x, sel));
      add(ca, "h3", "Registrations");
      const kp = add(ca, "div", "", "kpis");
      kp.innerHTML = [["University registrations", fmt(u.university[k]), `${u.subjects} subjects, ${fmt(u.sections)} sections, ${u.dates[k]}`, vv.ue],
        [`${lab} registrations`, fmt(ae[k]), sel.join(", ") || "no AFISE subject selected", vv.ae],
        [`${lab} share`, sh[k].toFixed(1) + "%", "of all registrations at Bowie State", vsE]]
        .map(([l, v, d, x], i) => `<div class="kpi${i ? " hl" : ""}"><div class="l">${esc(l)}</div><div class="v">${v}</div><div class="d">${d && d.h ? d.h : esc(d)}</div>${x || ""}</div>`).join("");
      hbar(box(ca), [lab, "Rest of the university"], [ae[k], u.university[k] - ae[k]], {colors: [C.gold, "#6f6f6f"], xLabel: "Registrations", rowHeight: 34});
      if (u.uni_ch && u.uni_ch[k] != null) {
        add(cb, "h3", "Credit hours");
        const kc = add(cb, "div", "", "kpis");
        kc.innerHTML = [["University credit hours", fmt(u.uni_ch[k]), "seats taken x course units, all subjects", vv.uc],
          [`${lab} credit hours`, fmt(ach[k]), sel.join(", ") || "no AFISE subject selected", vv.ac],
          [`${lab} share of credit hours`, chs[k].toFixed(1) + "%", "of all credit hours at Bowie State", vsC]]
          .map(([l, v, d, x], i) => `<div class="kpi${i ? " hl" : ""}"><div class="l">${esc(l)}</div><div class="v">${v}</div><div class="d">${d && d.h ? d.h : esc(d)}</div>${x || ""}</div>`).join("");
        hbar(box(cb), [lab, "Rest of the university"], [ach[k], u.uni_ch[k] - ach[k]], {colors: [C.gold, "#6f6f6f"], xLabel: "Student credit hours", rowHeight: 34});
      }
      if (!all6) add(p, "p", `Only the selected subjects (${sel.join(", ")}) count as AFISE above; the other AFISE subjects count toward the rest of the university. Choose subjects with the AFISE subject buttons above the tabs.`, "cap");
      add(p, "p", "University registrations count every seat taken in every section in the class search, the same measure as the AFISE numbers. They are collected separately and never added to AFISE totals; PHIS and PHIT count toward the university, not AFISE.", "cap");
    }
    }],
    ["Share over time", p => {
      add(p, "h2", `${lab} share of the university over time`);
      if (shareTrend) shareTrend(p);
      else add(p, "p", u ? `The share over time appears once the university has been collected on two days this semester (currently ${u.dates.length} day: ${u.dates[0]}).` : "The share over time appears once the university has been collected on two days this semester.", "cap");
      add(p, "h2", `${lab} registration change over time`);
      const afSer = t.dates.map((_, i) => sum(sel.map(s => (t.subj[s] ? t.subj[s].e[i] : 0) || 0)));
      regChangeCharts(p, t.dates, afSer, lab, {color: C.gold});
    }],
    // Every selected AFISE subject in one table; click one for its classes
    ["Program map", p => { subjectMap(p, mapRows(subj), "AFISE", "program"); }],
    ["Subjects at a glance", p => glanceTable(p, t, subj, "Every AFISE subject at a glance")],
    ["By subject", p => {
    const [a, b] = cols2(p);
    add(a, "h2", "Registrations by subject"); hbar(box(a), subj.map(r => r.s), subj.map(r => r.enrolled), {colors: subj.map(r => SUBJ_COLORS[r.s]), xLabel: "Registrations"});
    add(b, "h2", "Share of seats filled by subject"); hbar(box(b), subj.map(r => r.s), subj.map(r => r.fill == null ? null : r.fill * 100), {suffix: "%", fmt: ".0f", colors: subj.map(r => SUBJ_COLORS[r.s]), xLabel: "Seats filled"});
    const [c, d] = cols2(p);
    add(c, "h2", "Student credit hours by subject"); add(c, "p", "Seats taken times course units: the workload measure departments are usually judged on.", "cap");
    hbar(box(c), subj.map(r => r.s), subj.map(r => r.ch), {colors: subj.map(r => SUBJ_COLORS[r.s]), xLabel: "Credit hours"});
    add(d, "h2", "Sections by status");
    const sts = ["Open", "Wait List", "Closed"].filter(st => secs.some(s => s.st === st));
    heat(box(d), subj.map(r => r.s), sts, subj.map(r => sts.map(st => secs.filter(s => s.s === r.s && s.st === st).length)), {fmt: ".0f", legend: "Sections", color: C.purple, rowHeight: 34});
    }],
    ]);
  },
  "Growth"(p) {
    const t = T(), subs = state.subjects.filter(s => t.subj[s]);
    if (t.dates.length < 2) { add(p, "div", `Growth charts fill in from the second day of collection (collection of ${t.name} began ${fmtDay(t.dates[0])}). Each day adds a point.`, "note"); return; }
    const ser = seriesFor(t, subs), totalS = t.dates.map((_, i) => sum(ser.map(x => x.v[i])));
    const gains = ser.map(x => ({s: x.s, g: x.v[x.v.length - 1] - x.v[0]})).sort((a, b) => b.g - a.g);
    add(p, "p", `<b>Since ${shortDay(t.dates[0])}, seats taken in ${t.name} changed by ${signed(totalS[totalS.length - 1] - totalS[0])}.</b> Fastest growing: ${gains[0].s} (${signed(gains[0].g)}); slowest: ${gains[gains.length - 1].s} (${signed(gains[gains.length - 1].g)}).`);
    add(p, "h2", "Registrations over time, by subject");
    line(box(p), t.dates, ser.map(x => ({label: x.s, color: SUBJ_COLORS[x.s], values: x.v, annotate: "latest"})), {yLabel: "Registrations"});
    add(p, "h2", "Total registrations, all selected subjects");
    line(box(p), t.dates, [{label: "All subjects", color: C.blue, values: totalS}], {yLabel: "Registrations"});
    add(p, "h2", "Registrations gained or lost each day"); add(p, "p", "Blue: registrations added that day. Orange: registrations dropped. Each row is a subject.", "cap");
    heat(box(p), ser.map(x => x.s), t.dates.slice(1).map(shortDay), ser.map(x => x.v.slice(1).map((v, i) => v - x.v[i])), {fmt: "+,.0f", signed: true, legend: "Change", rowHeight: 34, extremes: true});
    const [a, b] = cols2(p);
    add(a, "h2", "Share of seats filled, over time");
    const caps = seriesFor(t, subs, "cap");
    line(box(a), t.dates, ser.map((x, j) => ({label: x.s, color: SUBJ_COLORS[x.s], values: x.v.map((v, i) => caps[j].v[i] ? v / caps[j].v[i] * 100 : null), annotate: "latest"})), {fmt: ".0f", suffix: "%", yLabel: "Seats filled"});
    add(b, "h2", "Each subject's share of all registrations");
    line(box(b), t.dates, ser.map(x => ({label: x.s, color: SUBJ_COLORS[x.s], values: x.v.map((v, i) => totalS[i] ? v / totalS[i] * 100 : null), annotate: "latest"})), {fmt: ".0f", suffix: "%", yLabel: "Share of registrations"});
    add(p, "h2", "Open, wait-listed and closed sections over time");
    const scol = {"Open": C.blue, "Wait List": C.gold, "Closed": C.orange};
    line(box(p), t.dates, Object.entries(t.status).map(([st, bys]) => ({label: st, color: scol[st] || C.purple,
      values: t.dates.map((_, i) => sum(subs.map(s => (bys[s] || [])[i] || 0))), annotate: "latest"})), {yLabel: "Sections"});
    if (t.week) {
      const now = byCourse(afiseSections(t)), moves = now.map(c => ({c: c.c, d: c.enrolled - (t.week_course[c.c] || 0)})).filter(m => m.d !== 0).sort((a, b) => b.d - a.d);
      const movers = moves.filter(m => m.d > 0).slice(0, 10).concat(moves.filter(m => m.d < 0).slice(-8));
      if (movers.length) { add(p, "h2", `Courses that gained or lost the most since ${fmtDay(t.week)}`);
        hbar(box(p), movers.map(m => m.c), movers.map(m => m.d), {signed: true, colors: movers.map(m => m.d > 0 ? C.blue : C.orange), xLabel: "Change in registrations"}); }
    }
    add(p, "h2", "Compared with past semesters at the same point");
    const first = (t.info || {}).first_class_day;
    const curves = DATA.terms.filter(o => o.info && o.info.first_class_day && o.dates.length >= 2);
    if (first && curves.length >= 2) {
      const dbs = d => Math.round((new Date(first) - new Date(d.slice(0, 10))) / 864e5);
      const xs = [...new Set(curves.flatMap(o => o.dates.map(d => Math.round((new Date(o.info.first_class_day) - new Date(d)) / 864e5))))].sort((a, b) => b - a);
      line(box(p), xs.map(String), curves.map((o, i) => { const m = {}; o.dates.forEach((d, k) => { m[Math.round((new Date(o.info.first_class_day) - new Date(d)) / 864e5)] = sum(subs.map(s => (o.subj[s] || {e: []}).e[k])); });
        return {label: o.name, color: [C.blue, C.magenta, C.gold, C.purple, C.orange][i % 5], values: xs.map(x => m[x] == null ? null : m[x])}; }), {categories: true, yLabel: "Registrations"});
      add(p, "p", `Each line is a semester's seats taken by days before its classes start; ${t.name} is ${dbs(t.latest)} days before its first class.`, "cap");
    } else add(p, "p", "This view compares semesters at the same number of days before classes start. It fills in as more semesters are collected from registration onward; the first full comparison will be Spring 2028 against Spring 2027.", "cap");
  },
  "Courses"(p) {
    const t = T(), secs = afiseSections(t), subj = bySubject(secs, ORDER()).map(r => r.s);
    add(p, "h2", "Registrations by subject and course level"); add(p, "p", "Shows how the student pipeline moves from introductory to upper-level and graduate courses.", "cap");
    const lvls = DATA.levels.filter(l => secs.some(s => s.lv === l));
    heat(box(p), subj, lvls, subj.map(s => lvls.map(l => sum(secs.filter(x => x.s === s && x.lv === l).map(x => x.e)))), {legend: "Registrations", rowHeight: 34});
    const g = subj.map(s => { const all = secs.filter(x => x.s === s), gr = all.filter(x => (x.lv || "").startsWith("Graduate")); return sum(all.map(x => x.e)) ? sum(gr.map(x => x.e)) / sum(all.map(x => x.e)) * 100 : 0; });
    if (g.some(v => v > 0)) { add(p, "h2", "Graduate share of registrations by subject"); hbar(box(p), subj, g, {fmt: ".0f", suffix: "%", colors: subj.map(s => SUBJ_COLORS[s]), xLabel: "Graduate share (%)"}); }
    add(p, "h2", "Seats filled in each course"); add(p, "p", "Each row is a course; the color shows the share of its seats taken, the label shows enrolled of limit.", "cap");
    const cs = byCourse(secs).sort((a, b) => a.s.localeCompare(b.s) || a.c.localeCompare(b.c));
    heat(box(p), cs.map(c => `${c.c}  ${c.t.slice(0, 28)}`), ["Seats filled"], cs.map(c => [c.fill == null ? null : c.fill * 100]), {fmt: ".0f", suffix: "%", text: cs.map(c => [`${c.enrolled}/${c.capacity}`]), legend: "Seats filled", rowHeight: 22});
    add(p, "h2", "Largest courses by registrations");
    const top = byCourse(secs).sort((a, b) => b.enrolled - a.enrolled).slice(0, 15);
    hbar(box(p), top.map(c => c.c), top.map(c => c.enrolled), {colors: top.map(c => SUBJ_COLORS[c.s]), xLabel: "Registrations"});
    add(p, "h2", "Class sizes"); add(p, "p", "How many sections have each number of registrations.", "cap");
    const bins = [["0–9", 0, 9], ["10–19", 10, 19], ["20–29", 20, 29], ["30–39", 30, 39], ["40+", 40, 1e9]];
    heat(box(p), subj, bins.map(b => b[0]), subj.map(s => bins.map(([, lo, hi]) => secs.filter(x => x.s === s && (x.e || 0) >= lo && (x.e || 0) <= hi).length)), {fmt: ".0f", legend: "Sections", color: C.purple, rowHeight: 34});
    const cols = [{k: "c", label: "Course"}, {k: "sec", label: "Section"}, {k: "t", label: "Title"}, {k: "st", label: "Status"}, {k: "e", label: "Enrolled", num: true}, {k: "cap", label: "Limit", num: true}, {k: "f", label: "Fill", bar: true}, {k: "m", label: "Meets"}];
    const withF = secs.map(s => ({...s, f: s.cap ? s.e / s.cap : null}));
    const [a, b] = cols2(p);
    add(a, "h2", "Full or wait-listed sections"); add(a, "p", "Demand may justify another section.", "cap");
    table(a, withF.filter(s => s.st !== "Open" || (s.f != null && s.f >= 1)).sort((x, y) => (y.f || 0) - (x.f || 0)), cols);
    add(b, "h2", "Small sections (under 8 registrations)"); add(b, "p", "Scheduled sections with few registrations so far; online sections are left out.", "cap");
    table(b, withF.filter(s => (s.e || 0) < 8 && s.sch).sort((x, y) => (x.e || 0) - (y.e || 0)), cols);
  },
  "Schedule"(p) {
    const t = T(), secs = afiseSections(t), subj = bySubject(secs, ORDER()).map(r => r.s);
    add(p, "h2", "When classes meet"); add(p, "p", "Registrations by meeting day and start time. Online and to-be-announced sections are left out.", "cap");
    const days = DATA.weekdays.filter(d => secs.some(s => s.d.includes(d)));
    heat(box(p), DATA.blocks, days, DATA.blocks.map(b => days.map(d => sum(secs.filter(s => s.blk === b && s.d.includes(d)).map(s => s.e)))), {legend: "Registrations", rowHeight: 34});
    {
      const pool = SCOPE ? secs : t.sections, rn = SCOPE ? "csday" : "sday";
      const plan = (SCOPE ? ORDER() : [...state.subjects.filter(s => DATA.subjects[s]), ...Object.keys(DATA.extra)]).filter(s => pool.some(x => x.s === s));
      const all = pool.filter(x => plan.includes(x.s) && x.span);
      const daysP = DATA.weekdays.filter(d => all.some(x => x.d.includes(d)));
      const grid = (keys, keyOf, day) => keys.map(k => DATA.hours.map(h => sum(all.flatMap(x => x.d.filter(d => !day || d === day)
        .map(d => (keyOf(x, d) === k && x.span[0] < (h + 1) * 60 && x.span[1] > h * 60) ? 1 : 0)))));
      add(p, "h2", "When each subject has classes in session");
      add(p, "p", (SCOPE ? "Sections meeting in each hour, by program." : "Sections meeting in each hour, by subject, with PHIS and PHIT shown for planning (they are not part of the AFISE totals).") + " Each meeting day counts once, so a Mon/Wed/Fri class adds three across the week. Dark cells are the busiest hours: placing a new section away from them, and away from the hours other subjects your students take are busy, keeps overlap low.", "cap");
      const pick = add(p, "div", "", "cap");
      pick.innerHTML = "Day " + ["All weekdays", ...daysP].map(d => `<label style="margin-right:10px"><input type="radio" name="${rn}" value="${d}" ${(state[rn] || "All weekdays") === d ? "checked" : ""}> ${d}</label>`).join("");
      const hb = box(p), busyNote = add(p, "p", "", "cap");
      const drawH = () => {
        hb.innerHTML = "";
        const day = !state[rn] || state[rn] === "All weekdays" ? null : state[rn];
        const v = grid(plan, x => x.s, day), keep = DATA.hours.map((_, i) => v.some(r => r[i] > 0));
        const cols = DATA.hour_labels.filter((_, i) => keep[i]);
        heat(hb, plan, cols, v.map(r => r.filter((_, i) => keep[i])), {legend: "Sections in session", color: C.purple, rowHeight: 34});
        busyNote.innerHTML = "Subjects with classes in each hour: " + cols.map((c, j) => `${c} ${v.filter(r => r.filter((_, i) => keep[i])[j] > 0).length}`).join(" · ") + ". Hours where many subjects meet at once are the ones most likely to clash for students taking courses in more than one subject.";
      };
      pick.querySelectorAll("input").forEach(i => i.onchange = () => { state[rn] = i.value; drawH(); });
      drawH();
      add(p, "h2", "Busiest hours across the week");
      add(p, "p", "All of these subjects together: sections in session by day and hour.", "cap");
      const dv = grid(daysP, (x, d) => d, null), dk = DATA.hours.map((_, i) => dv.some(r => r[i] > 0));
      heat(box(p), daysP, DATA.hour_labels.filter((_, i) => dk[i]), dv.map(r => r.filter((_, i) => dk[i])), {legend: "Sections in session", color: C.purple, rowHeight: 34});
    }
    add(p, "h2", "Meeting days by subject");
    heat(box(p), subj, days, subj.map(su => days.map(d => sum(secs.filter(s => s.s === su && s.d.includes(d)).map(s => s.e)))), {legend: "Registrations", rowHeight: 34});
    add(p, "h2", "Scheduled vs online or to be announced");
    const modes = ["Scheduled meetings", "Online or to be announced"];
    heat(box(p), subj, modes, subj.map(su => [sum(secs.filter(s => s.s === su && s.sch).map(s => s.e)), sum(secs.filter(s => s.s === su && !s.sch).map(s => s.e))]), {legend: "Registrations", color: C.gold, rowHeight: 34});
  },
  "University schedule"(p) {
    const t = T(), u = t.uni_sched;
    if (!u) { add(p, "div", `University meeting times for ${t.name} fill in after the next all-subjects collection (it runs every hour and takes a while to read every subject).`, "note"); return; }
    // The University tabs always cover every subject: all six AFISE subjects form the AFISE row
    const sel = AFISE_CODES, lab = u.afise;
    const rows = u.rows;
    const nTimed = rows.length, nAf = rows.filter(r => r[0] === lab).length;
    const k = add(p, "div", "", "kpis k3");
    const sref = prevMainTerm(t, y => y.uni_sched && y.uni_sched.n_all), sd = sref && sref.uni_subj ? sref.uni_subj.date : (sref || {}).latest;
    const sv = sref ? [vsHtml(u.n_all, sref.uni_sched.n_all, sref, sd, "sections"), vsHtml(nTimed, sref.uni_sched.rows.length, sref, sd, "timed sections")] : ["", ""];
    k.innerHTML = [["University sections", fmt(u.n_all), `${u.n_subjects} subjects`, sv[0]], ["With set meeting times", fmt(nTimed), `${fmt(u.n_all - nTimed)} online or to be announced`, sv[1]], [`${lab} share of timed sections`, (nAf / Math.max(nTimed, 1) * 100).toFixed(1) + "%", `${nAf} sections in ${sel.join(", ") || "no subject"}`]]
      .map(([l, v, d, e]) => `<div class="kpi"><div class="l">${l}</div><div class="v">${v}</div><div class="d">${d}</div>${e || ""}</div>`).join("");
    const grid = (keys, keyOf, day) => keys.map(key => DATA.hours.map(h => sum(rows.flatMap(x => x[1].filter(d => !day || d === day)
      .map(d => (keyOf(x, d) === key && x[2][0] < (h + 1) * 60 && x[2][1] > h * 60) ? 1 : 0)))));
    add(p, "h2", "When each subject has classes in session");
    add(p, "p", "Every subject at Bowie State. The six AFISE subjects are one row; the 15 other subjects with the most timed sections have their own rows and the rest are grouped. Each meeting day counts once, so a Mon/Wed/Fri class adds three across the week. This view is for planning only; the Schedule tab keeps the AFISE detail.", "cap");
    const days = DATA.weekdays.filter(d => rows.some(x => x[1].includes(d)));
    const pick = add(p, "div", "", "cap");
    pick.innerHTML = "Day " + ["All weekdays", ...days].map(d => `<label style="margin-right:10px"><input type="radio" name="uday" value="${d}" ${(state.uday || "All weekdays") === d ? "checked" : ""}> ${d}</label>`).join("");
    const hb = box(p);
    const drawU = () => {
      hb.innerHTML = "";
      const day = !state.uday || state.uday === "All weekdays" ? null : state.uday;
      const v = grid(u.order, x => x[0], day), keep = DATA.hours.map((_, i) => v.some(r => r[i] > 0));
      heat(hb, u.order, DATA.hour_labels.filter((_, i) => keep[i]), v.map(r => r.filter((_, i) => keep[i])), {legend: "Sections in session", color: C.purple, rowHeight: 30});
    };
    pick.querySelectorAll("input").forEach(i => i.onchange = () => { state.uday = i.value; drawU(); });
    drawU();
    add(p, "h2", "Busiest hours across the week");
    add(p, "p", "The whole university: sections in session by day and hour.", "cap");
    const dv = grid(days, (x, d) => d, null), dk = DATA.hours.map((_, i) => dv.some(r => r[i] > 0));
    heat(box(p), days, DATA.hour_labels.filter((_, i) => dk[i]), dv.map(r => r.filter((_, i) => dk[i])), {legend: "Sections in session", color: C.purple, rowHeight: 34});
    add(p, "h2", `${lab}'s share of the classes in session, by hour`);
    add(p, "p", "Of all university sections meeting in each hour across the week, the percent that are AFISE. Hours where AFISE's share is low but the university is busy are where AFISE students are most likely to have classes in other subjects.", "cap");
    const tot = grid(["all"], () => "all", null)[0], af = grid([u.afise], x => x[0], null)[0];
    const hk = DATA.hours.map((_, i) => tot[i] > 0);
    heat(box(p), [`${lab} share (%)`], DATA.hour_labels.filter((_, i) => hk[i]), [af.map((v, i) => +(v / Math.max(tot[i], 1) * 100).toFixed(1)).filter((_, i) => hk[i])], {legend: `${lab} share of sections in session (%)`, color: C.gold, rowHeight: 34});
    add(p, "p", "University sections in session across the week: " + DATA.hour_labels.map((l, i) => hk[i] ? `${l} ${tot[i]}` : "").filter(Boolean).join(" · ") + ".", "cap");
  },
  "University enrollment"(p) {
    const t = T(), u = t.uni_subj;
    if (!u) { add(p, "div", `University enrollment by subject for ${t.name} fills in after the next all-subjects collection.`, "note"); return; }
    const S = a => a.reduce((x, y) => x + (y || 0), 0);
    const rows = u.rows.map(r => ({s: r[0], sec: r[1], e: r[2], cap: r[3], ch: Math.round(r[4]), f: r[5], rs: r[6], cs: r[7], af: !!r[8], ph: r[0] in (DATA.extra || {})}));
    subTabs(p, "uni-enrollment", [["Subject map", p => {
    // The whole university in one picture: a tile per subject, sized by its registrations or credit hours
    subjectMap(p, rows, "the university", "subject", ` For every subject's numbers in a sortable table, open <a class="lnk" data-go="Subjects at a glance">Subjects at a glance</a>.`);
    }],
    ["Over time", p => {
      const uh = t.uni_hist;
      add(p, "h2", "University registration change over time");
      if (!uh || uh.dates.length < 2) {
        add(p, "p", uh ? `Registration change appears once the university has been collected on two days this semester (currently ${uh.dates.length} day: ${uh.dates[0]}).` : "Registration change appears once the university has been collected on two days this semester.", "cap");
        return;
      }
      const capDays = uh.dates.filter(d => (uh.capped[d] || []).length);
      regChangeCharts(p, uh.dates, uh.tot_e, "University", {color: C.blue, note: capDays.length ? `Collections before ${FULL_COUNT_DAY} (${capDays.join(", ")}) read only the first 50 results of some subjects, so a jump on ${FULL_COUNT_DAY} reflects a fuller count.` : ""});
      if (uh.tot_ch && uh.tot_ch.some(v => v != null)) {
        add(p, "h3", "University credit hours over time");
        line(box(p), uh.dates, [{label: "University credit hours", color: C.magenta, values: uh.tot_ch.map(v => Math.round(v || 0)), annotate: "latest"}], {yLabel: "Credit hours", height: 260});
      }
    }],
    ["Summary", p => {
    add(p, "p", `The whole university: every subject with classes this semester, from the all-subjects collection on ${u.date}. For AFISE on its own, open AFISE Dept. in the sidebar.`, "cap");
    const reg = S(rows.map(r => r.e)), cap = S(rows.map(r => r.cap));
    const byE = rows.slice().sort((a, b) => b.e - a.e), top5 = byE.slice(0, 5), top5Share = S(top5.map(r => r.e)) / Math.max(reg, 1) * 100;
    const full = rows.filter(r => r.sec >= 5 && r.f != null).sort((a, b) => b.f - a.f);
    const n50 = (() => { let c = 0, n = 0; for (const r of byE) { c += r.e; n++; if (c >= reg / 2) break; } return n; })();
    const ins = add(p, "div", "", "insight");
    ins.innerHTML = `<b>Largest:</b> ${top5.map(r => `${esc(r.s)} (${fmt(r.e)})`).join(", ")}; these five hold ${top5Share.toFixed(0)}% of all registrations, and ${n50} of ${rows.length} subjects hold half.` +
      (full.length ? `<br><b>Fullest</b> (5+ sections): ${full.slice(0, 3).map(r => `${esc(r.s)} ${Math.round(r.f)}%`).join(", ")}. <b>Most empty seats:</b> ${full.slice(-3).reverse().map(r => `${esc(r.s)} ${Math.round(r.f)}%`).join(", ")}.` : "");
    }]]);
  },
  "Subjects at a glance"(p) {
    const t = T(), u = t.uni_subj;
    if (!u) { add(p, "div", `University enrollment by subject for ${t.name} fills in after the next all-subjects collection.`, "note"); return; }
    const rows = u.rows.map(r => ({s: r[0], sec: r[1], e: r[2], cap: r[3], ch: Math.round(r[4]), f: r[5], rs: r[6], cs: r[7], af: !!r[8], ph: r[0] in (DATA.extra || {})}));
    add(p, "p", `Every subject at Bowie State in ${esc(t.name)} (${rows.length}). <b>Click a subject</b> to see its classes and their enrollment. Click a column heading to sort (click again to reverse). Bars compare each subject with the largest one; the seats-filled bar is out of 100%. Type in the box to find a subject.`, "cap");
    const q = h("input", {type: "search", placeholder: "Find a subject, e.g. BIOL"}); p.appendChild(q);
    const maxE = Math.max(...rows.map(r => r.e), 1), maxC = Math.max(...rows.map(r => r.ch), 1);
    const barN = (v, m, txt, gold) => `<span class="bar${gold ? " gold" : ""}"><i style="width:${Math.round((v || 0) / m * 100)}%"></i></span><span class="bn">${txt}</span>`;
    const wrap = h("div", {class: "tbl tbl-compact", style: "margin-top:8px"}); p.appendChild(wrap);
    const cols = [["s", "Subject", "t"], ["sec", "Sections", "n"], ["e", "Registrations (share of the university)", "b"],
                  ["ch", "Credit hours (share of the university)", "b"], ["f", "Seats filled", "b"]];
    let sortK = "e", asc = false;
    const draw = () => {
      const qq = q.value.trim().toLowerCase();
      const rs = rows.filter(r => !qq || r.s.toLowerCase().includes(qq)).sort((a, b) => { const x = a[sortK], y = b[sortK];
        const d = (x == null) - (y == null) || (typeof x === "number" ? x - y : String(x).localeCompare(String(y))); return asc ? d : -d; });
      wrap.innerHTML = `<table class="ut"><thead><tr>${cols.map(([k, l, kind]) => `<th data-k="${k}" class="${kind}">${l}${sortK === k ? (asc ? " ▲" : " ▼") : ""}</th>`).join("")}</tr></thead><tbody>` +
        rs.map(r => `<tr data-s="${esc(r.s)}" title="Click to see ${esc(r.s)}'s classes"><td class="t"><a class="subj">${esc(r.s)}</a></td><td class="n">${r.sec}</td>` +
          `<td class="b">${barN(r.e, maxE, fmt(r.e))}<span class="sh">${r.rs.toFixed(1)}%</span></td>` +
          `<td class="b">${barN(r.ch, maxC, fmt(r.ch))}<span class="sh">${r.cs.toFixed(1)}%</span></td>` +
          `<td class="b">${r.f == null ? "" : barN(r.f, 100, Math.round(r.f) + "%")}</td></tr>`).join("") + "</tbody></table>";
      wrap.querySelectorAll("th").forEach(th => th.onclick = () => { const kk = th.dataset.k; asc = sortK === kk ? !asc : kk === "s"; sortK = kk; draw(); });
      wrap.querySelectorAll("tbody tr").forEach(tr => tr.onclick = () => { const r = rows.find(x => x.s === tr.dataset.s);
        subjectModal(t, r.s, r, null); });
    };
    q.oninput = draw; draw();
  },
  "Subject group"(p) {
    const t = T(), u = t.uni_subj;
    if (!u) { add(p, "div", `Subject groups for ${t.name} fill in after the next all-subjects collection.`, "note"); return; }
    const all = u.rows.map(r => ({s: r[0], sec: r[1], e: r[2], cap: r[3], ch: Math.round(r[4]), f: r[5], rs: r[6], cs: r[7], af: !!r[8], ph: r[0] in (DATA.extra || {})}))
      .sort((a, b) => a.s.localeCompare(b.s));
    const codes = new Set(all.map(r => r.s)), S = a => a.reduce((x, y) => x + (y || 0), 0);
    const totE = S(all.map(r => r.e)), totC = S(all.map(r => r.ch)), totSec = S(all.map(r => r.sec));
    // Only subjects offered this semester can be chosen; the default group is the AFISE subjects selected at the top
    if (!state.grp || !state.grp.every(s => codes.has(s))) state.grp = AFISE_CODES.filter(s => codes.has(s));
    add(p, "p", `Combine any programs (subjects) offered this semester, AFISE ones included, to see what they add up to together: their registrations and credit hours together, and their share of the whole university. Figures come from the all-subjects collection on ${u.date}, the same source as the University enrollment tab.`, "cap");
    // Drag and drop: drag a program card from "All programs" into "Your combination" (or click it).
    // Drag it back, or click ✕, to take it out. Works with a mouse, a touchpad, or by tapping.
    // How to use it, in three plain steps, before anything else
    p.appendChild(h("div", {class: "cphow"}, `<b>How to combine programs</b><ol>
      <li><b>Pick programs:</b> drag a card from <i>All programs</i> into <i>Your combination</i>, or simply click it. Use the search box to find one by its code (for example BIOL).</li>
      <li><b>Change your mind:</b> drag a card back, or click its ✕. To begin again, press <b>Clear all</b> in the <i>Your combination</i> box.</li>
      <li><b>Read the results</b> below: the combined registrations and credit hours, and their share of the whole university, update as you go.</li></ol>`));
    const qb = h("div", {class: "cpquick"}, `<span class="muted">Or start from a ready-made combination:</span>`);
    const quick = [["All AFISE programs", () => all.filter(r => r.af).map(r => r.s)], ["PHIS & PHIT", () => all.filter(r => r.ph).map(r => r.s)],
                   ["10 largest programs", () => all.slice().sort((a, b) => b.e - a.e).slice(0, 10).map(r => r.s)]];
    quick.forEach(([l, f]) => { const b = h("button", {}, l); b.onclick = () => { state.grp = f(); drawPick(); drawOut(); }; qb.appendChild(b); });
    p.appendChild(qb);
    const board = h("div", {class: "cpboard"}); p.appendChild(board);
    const poolCol = h("div", {class: "cpcol"}), mineCol = h("div", {class: "cpcol"});
    board.append(poolCol, mineCol);
    poolCol.innerHTML = `<div class="cph"><b>1. All programs</b> <span class="muted">drag one across, or click it</span></div>`;
    const tools = h("div", {class: "cptools"});
    const q = h("input", {type: "search", placeholder: "Find a program, e.g. BIOL", autocomplete: "off"});
    const sortSel = h("select", {}, `<option value="size">Largest first</option><option value="az">A to Z</option>`);
    tools.append(q, sortSel); poolCol.appendChild(tools);
    const pool = h("div", {class: "cpzone pool"}); poolCol.appendChild(pool);
    mineCol.innerHTML = `<div class="cph cphr"><span><b>2. Your combination</b> <span class="muted">drop programs here</span></span><button class="cpclear" title="Remove every program and start fresh">↺ Clear all</button></div>`;
    const mine = h("div", {class: "cpzone mine"}); mineCol.appendChild(mine);
    mineCol.querySelector(".cpclear").onclick = () => { state.grp = []; drawPick(); drawOut(); };
    const card = (r, inMine) => `<div class="cpcard${r.af ? " af" : r.ph ? " ph" : ""}" draggable="true" data-s="${esc(r.s)}" title="${inMine ? "Drag back or click ✕ to take out" : "Drag into Your combination, or click to add"}">` +
      `<b>${esc(r.s)}</b><span class="muted">${fmt(r.e)} reg · ${fmt(r.ch)} cr hrs</span>${inMine ? `<button class="cpx" data-s="${esc(r.s)}" aria-label="Take ${esc(r.s)} out">✕</button>` : ""}</div>`;
    const setGrp = g => { state.grp = g; drawPick(); drawOut(); };
    const addS = code => { if (codes.has(code) && !state.grp.includes(code)) setGrp([...state.grp, code]); };
    const delS = code => setGrp(state.grp.filter(x => x !== code));
    const drawPick = () => {
      const qq = q.value.trim().toLowerCase();
      const avail = all.filter(r => !state.grp.includes(r.s) && (!qq || r.s.toLowerCase().includes(qq)))
        .sort(sortSel.value === "az" ? (a, b) => a.s.localeCompare(b.s) : (a, b) => b.e - a.e);
      pool.innerHTML = avail.map(r => card(r, false)).join("") || `<p class="cap">${qq ? "No program matches." : "Every program is in your combination."}</p>`;
      const g = all.filter(r => state.grp.includes(r.s));
      mine.innerHTML = g.length ? g.map(r => card(r, true)).join("") : `<div class="cpempty">Drag programs here<br><span class="muted">or click any program on the left</span></div>`;
      mine.insertAdjacentHTML("afterbegin", g.length ? `<div class="cpsum">${g.length} program${g.length > 1 ? "s" : ""} · ${fmt(S(g.map(r => r.e)))} registrations · ${fmt(S(g.map(r => r.ch)))} credit hours</div>` : "");
      pool.querySelectorAll(".cpcard").forEach(c => c.onclick = () => addS(c.dataset.s));
      mine.querySelectorAll(".cpx").forEach(x => x.onclick = e => { e.stopPropagation(); delS(x.dataset.s); });
      board.querySelectorAll(".cpcard").forEach(c => c.ondragstart = e => { e.dataTransfer.setData("text/plain", c.dataset.s); e.dataTransfer.effectAllowed = "move"; c.classList.add("dragging"); });
      board.querySelectorAll(".cpcard").forEach(c => c.ondragend = () => c.classList.remove("dragging"));
    };
    const dropTo = (zone, fn) => {
      zone.ondragover = e => { e.preventDefault(); zone.classList.add("over"); };
      zone.ondragleave = () => zone.classList.remove("over");
      zone.ondrop = e => { e.preventDefault(); zone.classList.remove("over"); const code = e.dataTransfer.getData("text/plain"); if (code) fn(code); };
    };
    dropTo(mine, addS); dropTo(pool, delS);
    q.oninput = drawPick; sortSel.onchange = drawPick;
    const out = h("div"), below = h("div"), facPane = h("div");
    const cpBar = h("div", {class: "mtabs", role: "tablist"});
    const cpPanes = [h("div", {class: "tsec-pane on"}), h("div", {class: "tsec-pane"}), h("div", {class: "tsec-pane"})];
    // Move existing picker UI into Tab 1 ("Pick programs")
    [...p.children].forEach(el => cpPanes[0].appendChild(el));
    cpPanes[1].append(out, below);
    cpPanes[2].append(facPane);
    p.append(cpBar, ...cpPanes);
    const cpLabels = ["1. Pick programs", "2. Totals & charts", "3. Faculty"];
    const cpBtns = cpLabels.map((lbl, i) => {
      const b = h("button", {type: "button", class: "tab" + (i === 0 ? " on" : ""), role: "tab"}, esc(lbl));
      b.onclick = () => showCp(i);
      cpBar.appendChild(b);
      return b;
    });
    const showCp = i => {
      SUBTAB["combine"] = i;
      cpPanes.forEach((pn, j) => pn.classList.toggle("on", j === i));
      cpBtns.forEach((bt, j) => { bt.classList.toggle("on", j === i); bt.setAttribute("aria-selected", j === i ? "true" : "false"); });
      window.scrollTo({top: 0, behavior: "instant"});
    };
    const drawOut = () => {
      out.innerHTML = ""; below.innerHTML = ""; facPane.innerHTML = "";
      const g = all.filter(r => state.grp.includes(r.s));
      cpBtns[1].textContent = `2. Totals & charts (${g.length})`;
      add(out, "h2", `What ${g.length ? (g.length === 1 ? g[0].s : `these ${g.length} programs`) : "they"} add up to`);
      if (!g.length) { add(out, "div", "Drag or click one or more programs on the Pick programs tab to see their totals.", "note"); add(facPane, "div", "Pick one or more programs first to see their instructors.", "note"); cpBtns[2].textContent = "3. Faculty (0)"; return; }
      const ge = S(g.map(r => r.e)), gc = S(g.map(r => r.ch)), gs = S(g.map(r => r.sec)), gcap = S(g.map(r => r.cap));
      
      const k = add(out, "div", "", "kpis");
      // against the previous fall or spring semester, over the same programs
      const gref = prevMainTerm(t, x => x.uni_subj && x.uni_subj.rows.length), gv = {};
      if (gref) { const rr = gref.uni_subj.rows.filter(r => state.grp.includes(r[0])), d = gref.uni_subj.date;
        gv.e = vsHtml(ge, S(rr.map(r => r[2])), gref, d, "registrations"); gv.c = vsHtml(gc, Math.round(S(rr.map(r => r[4]))), gref, d, "credit hours");
        gv.s = vsHtml(gs, S(rr.map(r => r[1])), gref, d, "sections"); gv.cap = vsHtml(gcap, S(rr.map(r => r[3])), gref, d, "seats"); }
      k.innerHTML = [["Registrations", fmt(ge), `${(ge / Math.max(totE, 1) * 100).toFixed(1)}% of the university's ${fmt(totE)}`, gv.e],
        ["Credit hours", fmt(gc), `${(gc / Math.max(totC, 1) * 100).toFixed(1)}% of the university's ${fmt(totC)}`, gv.c],
        ["Sections", fmt(gs), `${(gs / Math.max(totSec, 1) * 100).toFixed(1)}% of ${fmt(totSec)} sections`, gv.s],
        ["Seats filled", gcap ? Math.round(ge / gcap * 100) + "%" : "–", `${fmt(ge)} of ${fmt(gcap)} seats`, gv.cap]]
        .map(([l, v, d, x], i) => `<div class="kpi${i < 2 ? " hl" : ""}"><div class="l">${l}</div><div class="v">${v}</div><div class="d">${d}</div>${x || ""}</div>`).join("");
      add(out, "h3", "Share of the university");
      hbar(box(out), ["Your combination: registrations", "Rest of university: registrations", "Your combination: credit hours", "Rest of university: credit hours"],
        [ge / totE * 100, 100 - ge / totE * 100, gc / totC * 100, 100 - gc / totC * 100],
        {suffix: "%", fmt: ".1f", xLabel: "Percent of the university", rowHeight: 30, colors: [C.gold, "#6f6f6f", C.magenta, "#6f6f6f"]});
      // Below, side by side: what each subject brings to the group, and how the group's share has moved
      const [a, b] = cols2(below);
      const gg = g.slice().sort((x, y) => y.e - x.e);
      add(a, "h2", "What each program brings");
      add(a, "p", "Registrations and credit hours by subject; the label is each subject's share of the university.", "cap");
      hbar(box(a), gg.map(r => `${r.s} (${r.rs.toFixed(1)}%)`), gg.map(r => r.e), {xLabel: "Registrations", rowHeight: 22, colors: gg.map(() => C.gold)});
      const gch = g.slice().sort((x, y) => y.ch - x.ch);
      hbar(box(a), gch.map(r => `${r.s} (${r.cs.toFixed(1)}%)`), gch.map(r => r.ch), {xLabel: "Credit hours", rowHeight: 22, colors: gch.map(() => C.magenta)});
      add(b, "h2", "The combination's share over time");
      const uh = t.uni_hist, ix = uh ? uh.dates.map((d, i) => d >= FULL_COUNT_DAY ? i : -1).filter(i => i >= 0) : [];
      if (ix.length >= 2) {
        const se = ix.map(i => uh.tot_e[i] ? S(g.map(r => (uh.e[r.s] || [])[i] || 0)) / uh.tot_e[i] * 100 : null);
        const sc = ix.map(i => uh.tot_ch[i] ? S(g.map(r => (uh.ch[r.s] || [])[i] || 0)) / uh.tot_ch[i] * 100 : null);
        add(b, "p", `One point per daily all-subjects collection since ${FULL_COUNT_DAY} (${ix.length} so far).`, "cap");
        line(box(b), ix.map(i => uh.dates[i]), [{label: "Share of registrations", color: C.gold, values: se}, {label: "Share of credit hours", color: C.magenta, values: sc}],
          {yLabel: "Group share of the university", fmt: ".1f", suffix: "%", height: 300});
      } else add(b, "div", `Tracking starts ${FULL_COUNT_DAY}, the first day every subject was counted in full. The trend appears after the next daily collection.`, "note");
      // 6. Everyone who teaches in the combination: cards here, each card's charts in a pop-up window
      const TBA = FAC_TBA, {rows, fl} = facultyOf(t, g.map(r => r.s));
      const namedCount = fl.filter(f => f.n !== TBA).length;
      cpBtns[2].textContent = `3. Faculty (${namedCount})`;
      const fb = facPane;
      add(fb, "h2", `Who teaches in ${g.length === 1 ? g[0].s : "these programs"} (${namedCount} instructors)`);
      if (!rows.length) { add(fb, "div", "Instructors appear after the next all-subjects collection.", "note"); return; }
      add(fb, "p", "Sorted by registrations. Sections with no named instructor are grouped in the last card. <b>Click a card</b> to open that instructor's charts in a pop-up window.", "cap");
      add(fb, "div", SAME_NAME_NOTE + " Names marked in red teach two classes at overlapping times, a sign that they are two people.", "note same-name");
      // Find people fast: search by name, and/or show one program's instructors only
      const fbar = add(fb, "div", "", "fbar");
      const fq = add(fbar, "input", "", "fq"); fq.type = "search"; fq.placeholder = "Find an instructor";
      const progs = g.map(r => r.s).filter(sj => fl.some(f => f.subj.has(sj)));
      let fprog = null;
      const fchips = add(fbar, "div", "", "fchips");
      fchips.innerHTML = `<span class="fcl">Program:</span><button type="button" class="fchip on" data-p="">All</button>` +
        progs.map(sj => `<button type="button" class="fchip" data-p="${sj}">${sj} <small>${fl.filter(f => f.n !== TBA && f.subj.has(sj)).length}</small></button>`).join("");
      const fcount = add(fbar, "span", "", "fcount");
      const fg = add(fb, "div", "", "faccards");
      fg.innerHTML = facCardsHtml(fl);
      const ffilter = () => {
        const v = fq.value.trim().toLowerCase(); let n = 0;
        fg.querySelectorAll(".faccard").forEach(c => { const f = fl[c.dataset.i];
          const ok = (!v || f.n.toLowerCase().includes(v)) && (!fprog || f.subj.has(fprog));
          c.style.display = ok ? "" : "none"; if (ok && f.n !== TBA) n++; });
        fcount.textContent = `${n} instructor${n === 1 ? "" : "s"} shown`;
      };
      fq.oninput = ffilter;
      fchips.querySelectorAll(".fchip").forEach(b => b.onclick = () => { fprog = b.dataset.p || null;
        fchips.querySelectorAll(".fchip").forEach(x => x.classList.toggle("on", x === b)); ffilter(); });
      ffilter();
      fg.querySelectorAll(".faccard").forEach(c => c.onclick = () => {
        fg.querySelectorAll(".faccard").forEach(o => o.classList.toggle("on", o === c));
        facultyModal(t, fl[c.dataset.i], {total: ge, label: "the combination's"});
      });
      [out, below].forEach(el => el.querySelectorAll("iframe.chart").forEach(f => {
        const par = f.parentElement;
        if (par && par.tagName === "DIV" && !par.className && par.children.length === 1 && !par.closest(".cols > div")) par.classList.add("chart-card");
      }));
    };
    p.dataset.tabbed = "1";
    drawPick(); drawOut();
    showCp(Math.min(SUBTAB["combine"] || 0, 2));
  },
  "University"(p) {
    const t = T(), rows = (t.uni_subj || {}).rows || [];
    const tot = rows.reduce((x, r) => x + r[2], 0), secs = rows.reduce((x, r) => x + r[1], 0);
    const nIns = new Set(Object.values(t.uni_secs || {}).flatMap(a => a.map(r => r[7]).filter(n => n && !FAC_TBA_RE.test(n)))).size;
    const fullest = [...rows].filter(r => r[1] >= 5 && r[3]).sort((a, b) => b[2] / b[3] - a[2] / a[3])[0];
    const cards = [
      ["University enrollment", "The whole university in numbers, with a clickable map of every subject.", rows.length ? `${fmt(tot)} registrations · ${rows.length} subjects` : ""],
      ["Subjects at a glance", "Every subject in one sortable table: sections, registrations, credit hours, seats filled.", rows.length ? `${rows.length} subjects` : ""],
      ["University schedule", "When classes meet across the week: busiest days and times.", secs ? `${fmt(secs)} sections` : ""],
      ["University changes", "What changed since the last check, subject by subject and section by section.", ""],
      ["University semesters", "Every semester's totals, and how any two semesters differ, subject by subject.", `${DATA.terms.length} semesters`],
      ["Faculty search", "Find any instructor and open their classes, formats and fill rates.", nIns ? `${fmt(nIns)} instructors` : ""],
      ["Subject group", "Pick programs and see what they add up to together, and who teaches them.", fullest ? `Fullest: ${fullest[0]} ${Math.round(fullest[2] / fullest[3] * 100)}%` : ""],
      ["Data health", "Is the data current? Collection times, checks and Ask AI use.", ""],
    ];
    add(p, "h2", `University · ${t.name}`);
    add(p, "p", "Pick a page. Each opens in a pop-up window, so this page stays short; close it (or press Esc) to come back here.", "cap");
    const grid = add(p, "div", "", "deptcards hubcards");
    grid.innerHTML = cards.map(([n, d, k]) => `<button type="button" class="deptcard hubcard" data-n="${n}"><b>${esc(LABEL[n] || n)}</b><span class="full">${esc(d)}</span>${k ? `<span>${esc(k)}</span>` : ""}<span class="go">Open →</span></button>`).join("");
    grid.querySelectorAll(".hubcard").forEach(b => b.onclick = () => SHOW(b.dataset.n));
  },
  "Departments"(p) {
    const t = T(), us = (t.uni_subj || {}).rows || [], uTot = us.reduce((x, r) => x + r[2], 0);
    add(p, "h2", `Departments · ${t.name}`);
    add(p, "p", "Select a department to open its workspace in the sidebar — overview, growth, courses, schedule, rooms, changes, all sections, semester comparisons, and faculty. Add future departments in one config entry.", "cap");
    const colleges = [...new Set(DEPTS.map(d => d[3]).filter(Boolean))];
    let q = "", cFilt = "All";
    let bar = null;
    if (DEPTS.length > 1 || colleges.length > 1) {
      bar = add(p, "div", "", "dir-toolbar");
      const inp = add(bar, "input", "", "fq"); inp.type = "search"; inp.placeholder = "Filter departments or subjects…";
      inp.oninput = () => { q = inp.value.trim().toLowerCase(); draw(); };
      if (colleges.length > 1) {
        ["All", ...colleges].forEach(c => {
          const b = h("button", {type: "button", class: "chip" + (c === "All" ? " on" : "")}, esc(c));
          b.onclick = () => { cFilt = c; bar.querySelectorAll(".chip").forEach(x => x.classList.toggle("on", x === b)); draw(); };
          bar.appendChild(b);
        });
      }
    }
    const grid = add(p, "div", "", "deptcards");
    const draw = () => {
      const shown = DEPTS.filter(([d, full, , parent]) =>
        (cFilt === "All" || parent === cFilt) &&
        (!q || (d + " " + full + " " + (parent || "")).toLowerCase().includes(q)));
      grid.innerHTML = shown.map(([d, full, , parent]) => {
        const meta = (DATA.departments || {})[d] || {};
        const codes = meta.subjects || (d === "AFISE" ? Object.keys(DATA.subjects) : []);
        const x = d === "AFISE" ? totals(t.sections.filter(s => s.s in DATA.subjects)) : null;
        const share = x && uTot ? ` · ${(x.enrolled / uTot * 100).toFixed(1)}% of the university` : "";
        let chg = "";
        if (x) { const ref = prevMainTerm(t, y => (y.sections || []).some(s => s.s in DATA.subjects));
          if (ref) { const rx = totals(ref.sections.filter(s => s.s in DATA.subjects)), sn = afiseShares(t, AFISE_CODES), sp = afiseShares(ref, AFISE_CODES);
            chg = chgLine(ref, [chgChip(x.enrolled, rx.enrolled, "registrations", "registration"), chgChip(x.sections, rx.sections, "sections", "section", false),
              chgChip(x.capacity, rx.capacity, "seats", "seat"), sn && sp ? shareChip(sn[0], sp[0]) : ""]); } }
        return `<button type="button" class="deptcard" data-d="${esc(d)}">` +
          `${parent ? `<span class="dir-pill">${esc(parent)}</span>` : ""}` +
          `<b>${esc(d)}</b><span class="full">${esc(full)}</span>` +
          `${codes.length ? `<span class="progs">${codes.map(s => `<span title="${esc(DATA.subjects[s] || progName(s))}">${esc(s)}</span>`).join("")}</span>` : ""}` +
          (x ? `<span>${fmt(x.enrolled)} registrations · ${x.sections} sections · ${pct(x.fill)} filled${share}</span>${dayChg(t, AFISE_CODES)}${chg}` : "") +
          `<span class="go">Open ${esc(d)} →</span></button>`;
      }).join("") || `<div class="note">No departments match your filter.</div>`;
      grid.querySelectorAll(".deptcard").forEach(b => b.onclick = () => {
        const d = DEPTS.find(([k]) => k === b.dataset.d);
        if (d) SHOW(lastIn["dept:" + d[0]] || d[2][0]);
      });
    };
    draw();
  },
  "Faculty search"(p) {
    const t = T();
    const subjects = [...new Set([...Object.keys(t.uni_secs || {}), ...Object.keys(DATA.subjects), ...Object.keys(DATA.extra || {})])];
    const {rows, fl} = facultyOf(t, subjects);
    const named = fl.filter(f => f.n !== FAC_TBA), total = rows.reduce((x, r) => x + r.e, 0);
    add(p, "h2", `Find an instructor · ${t.name}`);
    if (!rows.length) { add(p, "div", "Instructors appear after the next all-subjects collection.", "note"); return; }
    add(p, "p", `Type part of a name to find anyone teaching at Bowie State this semester (${fmt(named.length)} instructors across ${subjects.length} subjects). <b>Click a card</b> to open that instructor's charts in a pop-up window. Sections with no named instructor are grouped in one card.`, "cap");
    add(p, "div", SAME_NAME_NOTE + " Names marked in red teach two classes at overlapping times, a sign that they are two people.", "note same-name");
    const bar = add(p, "div", "", "fbar");
    const q = add(bar, "input", "", "fq fq-big"); q.type = "search"; q.placeholder = "Type an instructor's name, e.g. Kang";
    const count = add(bar, "span", "", "fcount");
    const grid = add(p, "div", "", "faccards");
    const draw = () => {
      const v = q.value.trim().toLowerCase();
      const hits = fl.map((f, i) => [f, i]).filter(([f]) => !v || f.n.toLowerCase().includes(v));
      const shown = v ? hits : hits.slice(0, 24);
      grid.innerHTML = shown.map(([f, i]) => facCardsHtml([f]).replace('data-i="0"', `data-i="${i}"`)).join("");
      count.textContent = v ? `${hits.length} match${hits.length === 1 ? "" : "es"}` : `Showing the 24 instructors with the most registrations · type to search all ${fmt(named.length)}`;
      if (v && !hits.length) grid.innerHTML = `<div class="note">No instructor this semester matches "${esc(q.value.trim())}". Try part of the last name.</div>`;
      grid.querySelectorAll(".faccard").forEach(c => c.onclick = () => {
        grid.querySelectorAll(".faccard").forEach(o => o.classList.toggle("on", o === c));
        facultyModal(t, fl[c.dataset.i], {total, label: "the university's"});
      });
    };
    q.oninput = draw; draw(); q.focus();
  },
  "University changes"(p) {
    const t = T(), uh = t.uni_hist;
    if (!uh || uh.dates.length < 2 || uh.dates[uh.dates.length - 2] < FULL_COUNT_DAY) {
      add(p, "div", `Change tracking starts ${FULL_COUNT_DAY}, the first day every subject was counted in full (earlier days missed results past the first page). The first comparison appears after the next daily all-subjects collection.`, "note"); return; }
    const k = uh.dates.length - 1, pd = uh.dates[k - 1], nd = uh.dates[k];
    add(p, "h2", `What changed across the university from ${pd} to ${nd}`);
    const short = uh.capped[pd] || [];
    if (short.length) add(p, "div", `Heads up: until Dec 25, 2026 the collector read only the first page (50 results) of each subject's search. ${short.join(", ")} grew mostly because they are now counted in full, not because students registered.`, "note");
    const capDays = uh.dates.filter(d => (uh.capped[d] || []).length);
    regChangeCharts(p, uh.dates, uh.tot_e, "University", {color: C.blue, note: capDays.length ? `Collections before ${FULL_COUNT_DAY} (${capDays.join(", ")}) read only the first 50 results of some subjects, so a jump on ${FULL_COUNT_DAY} reflects a fuller count.` : ""});
    const subs = Object.keys(uh.e).map(s => ({s, b: uh.e[s][k - 1], e: uh.e[s][k], cb: Math.round((uh.ch[s] || [])[k - 1] || 0), ce: Math.round((uh.ch[s] || [])[k] || 0)}))
      .filter(r => r.b != null || r.e != null).map(r => ({...r, d: (r.e || 0) - (r.b || 0), dc: r.ce - r.cb, note: short.includes(r.s) ? "fuller count" : ""}));
    const dT = uh.tot_e[k] - uh.tot_e[k - 1], dC = Math.round(uh.tot_ch[k] - uh.tot_ch[k - 1]);
    const kp = add(p, "div", "", "kpis");
    kp.innerHTML = [["Total registrations", fmt(uh.tot_e[k]), `${signed(dT)} since ${pd}`], ["Total credit hours", fmt(Math.round(uh.tot_ch[k])), `${signed(dC)} since ${pd}`],
      ["Subjects that gained", subs.filter(r => r.d > 0).length, "registrations up"], ["Subjects that lost", subs.filter(r => r.d < 0).length, "registrations down"]]
      .map(([l, v, d]) => `<div class="kpi"><div class="l">${l}</div><div class="v">${v}</div><div class="d">${d && d.h ? d.h : esc(d)}</div></div>`).join("");
    // Section by section, grouped by subject, when the previous day's sections were kept
    const up = t.uni_prev, bySubj = {};
    const grp = sj => bySubj[sj] || (bySubj[sj] = {changed: [], added: [], removed: []});
    if (up && up.rows) {
      const pr = up.rows, nowN = new Set();
      Object.entries(t.uni_secs || {}).forEach(([sj, list]) => list.forEach(x => { const nb = x[8]; nowN.add(nb);
        const row = {c: `${sj} ${x[0]}`, t: x[1], sec: x[2], e: x[5], cap: x[6]};
        if (!pr[nb]) grp(sj).added.push(row);
        else if (pr[nb][3] !== x[5] || pr[nb][4] !== x[6]) grp(sj).changed.push({...row, b: pr[nb][3], d: (x[5] || 0) - (pr[nb][3] || 0)}); }));
      Object.entries(pr).forEach(([nb, v]) => { if (!nowN.has(nb)) grp(v[0]).removed.push({c: `${v[0]} ${v[1]}`, sec: v[2], t: v[5], e: v[3], cap: v[4]}); });
      Object.values(bySubj).forEach(g => g.changed.sort((x, y) => Math.abs(y.d) - Math.abs(x.d)));
    }
    const nChanged = g => g ? g.changed.length + g.added.length + g.removed.length : 0;
    const moved = subs.filter(r => r.d !== 0 || r.dc !== 0 || nChanged(bySubj[r.s])).map(r => ({...r, k: nChanged(bySubj[r.s])}))
      .sort((a, b) => Math.abs(b.d) - Math.abs(a.d) || b.k - a.k);
    const when = up && up.rows ? `${up.date || pd} → ${t.uni_secs_date || nd}` : `${pd} → ${nd}`;
    const openSubj = sj => changesModal(t, sj, bySubj[sj] || {changed: [], added: [], removed: []}, when);
    const [a, b] = cols2(p);
    add(a, "h3", "Biggest changes by subject");
    if (moved.length) hbar(box(a), moved.slice(0, 15).map(r => r.s + (r.note ? " *" : "")), moved.slice(0, 15).map(r => r.d), {xLabel: "Change in registrations", rowHeight: 20, colors: moved.slice(0, 15).map(r => r.d >= 0 ? C.blue : C.orange)});
    else add(a, "p", "No subject's registrations changed.");
    add(b, "h3", "Every subject that changed");
    if (moved.length) {
      add(b, "p", up && up.rows ? "<b>Click a subject</b> to see exactly which of its classes changed." : "Class-by-class detail starts with the next all-subjects collection.", "cap");
      changedSubjectsTable(b, moved, openSubj, [["dc", "Credit hours"], ["note", "Note"]]);
    } else add(b, "p", "Nothing changed.");
  },
  "University semesters"(p) {
    // Each semester's latest all-subjects collection, for every subject at the university
    const keep = n => !((n.startsWith("Winter") && !state.inclWinter) || (n.startsWith("Summer") && !state.inclSummer));
    const ts = DATA.terms.slice().reverse().filter(t => t.uni_hist && keep(t.name));
    add(p, "h2", "University registrations in each semester");
    add(p, "p", "Each semester's latest all-subjects collection. A registration is one seat taken in one section. Semesters still registering are counts so far.", "cap");
    const ck = add(p, "div", "", "cap");
    ck.innerHTML = `<label><input type="checkbox" id="ucW" ${state.inclWinter ? "checked" : ""}> Include Winter</label> &nbsp; <label><input type="checkbox" id="ucS" ${state.inclSummer ? "checked" : ""}> Include Summer</label>`;
    const redo = () => { state.inclWinter = ck.querySelector("#ucW").checked; state.inclSummer = ck.querySelector("#ucS").checked; p.innerHTML = ""; RENDER["University semesters"](p); };
    ck.querySelector("#ucW").onchange = redo; ck.querySelector("#ucS").onchange = redo;
    if (!ts.length) { add(p, "div", "University numbers appear after the first all-subjects collection.", "note"); return; }
    const last = t => t.uni_hist.dates.length - 1;
    const val = (t, s) => (t.uni_hist.e[s] || [])[last(t)] || 0;
    const capd = t => t.uni_hist.capped[t.uni_hist.dates[last(t)]] || [];
    const [a, b] = cols2(p);
    add(a, "h3", "Total registrations");
    hbar(box(a), ts.map(t => t.name + (capd(t).length ? " *" : "")), ts.map(t => t.uni_hist.tot_e[last(t)]), {highlight: [state.term], xLabel: "Registrations, every subject", rowHeight: 30});
    add(b, "h3", "Total credit hours");
    hbar(box(b), ts.map(t => t.name + (capd(t).length ? " *" : "")), ts.map(t => Math.round(t.uni_hist.tot_ch[last(t)])), {highlight: [state.term], xLabel: "Credit hours, every subject", rowHeight: 30, colors: ts.map(() => C.magenta)});
    const flagged = ts.filter(t => capd(t).length);
    if (flagged.length) add(p, "p", "* Collected before Dec 25, 2026, when only the first page (50 results) of each subject's search was read: " + flagged.map(t => `${t.name} (${capd(t).join(", ")})`).join("; ") + " may be undercounted.", "cap");
    if (ts.length < 2) { add(p, "p", "The comparison below needs a second semester with an all-subjects collection.", "cap"); return; }
    add(p, "h2", "Difference between two semesters, every subject");
    const names = ts.map(t => t.name);
    if (!names.includes(state.udA)) state.udA = names[names.length - 2];
    if (!names.includes(state.udB)) state.udB = names[names.length - 1];
    const pick = add(p, "div", "", "cap");
    const opts = v => names.map(n => `<option${n === v ? " selected" : ""}>${esc(n)}</option>`).join("");
    pick.innerHTML = `First semester <select id="udA">${opts(state.udA)}</select> &nbsp; Second semester <select id="udB">${opts(state.udB)}</select> &nbsp; Click a column heading to sort.`;
    const holder = box(p);
    const draw = () => {
      holder.innerHTML = "";
      const A = ts.find(t => t.name === state.udA), B = ts.find(t => t.name === state.udB);
      const subs = [...new Set([...Object.keys(A.uni_hist.e), ...Object.keys(B.uni_hist.e)])];
      const rows = subs.map(s => ({s, a: val(A, s), b: val(B, s), d: val(B, s) - val(A, s), pct: val(A, s) ? Math.round((val(B, s) - val(A, s)) / val(A, s) * 100) : null,
        note: capd(A).includes(s) || capd(B).includes(s) ? "may be undercounted" : ""})).filter(r => r.a || r.b).sort((x, y) => Math.abs(y.d) - Math.abs(x.d));
      const tA = A.uni_hist.tot_e[last(A)], tB = B.uni_hist.tot_e[last(B)];
      add(holder, "p", `<b>Total:</b> ${fmt(tA)} in ${esc(A.name)} → ${fmt(tB)} in ${esc(B.name)} (${signed(tB - tA)}). <b>${rows.filter(r => r.d > 0).length}</b> subjects up, <b>${rows.filter(r => r.d < 0).length}</b> down.`);
      const [x, y] = cols2(holder);
      add(x, "h3", "Biggest moves");
      const top = rows.slice(0, 15);
      hbar(box(x), top.map(r => r.s + (r.note ? " *" : "")), top.map(r => r.d), {xLabel: `Change, ${A.name} → ${B.name}`, rowHeight: 20, colors: top.map(r => r.d >= 0 ? C.blue : C.orange)});
      add(y, "h3", "Every subject");
      table(y, rows, [{k: "s", label: "Subject"}, {k: "a", label: A.name, num: true}, {k: "b", label: B.name, num: true}, {k: "d", label: "Change", num: true}, {k: "pct", label: "Change %", num: true}, {k: "note", label: "Note"}]);
    };
    pick.querySelector("#udA").onchange = e => { state.udA = e.target.value; draw(); };
    pick.querySelector("#udB").onchange = e => { state.udB = e.target.value; draw(); };
    draw();
  },
  "Rooms"(p) {
    const t = T(), secs = afiseSections(t);
    if (!secs.some(s => s.b)) { add(p, "div", "Rooms are read from each class's details; this view fills in after the next collection.", "note"); return; }
    const inRoom = secs.filter(s => s.r), online = secs.filter(s => s.b === "Online").length, tba = secs.filter(s => s.b === "Not assigned yet").length;
    add(p, "p", "Room labels: BGS = Business and Grad Studies, MLK = Martin Luther King Jr Center.", "cap");
    add(p, "p", `<b>${inRoom.length} of ${secs.length} sections have a room;</b> ${online} ${online === 1 ? "is" : "are"} online and ${tba} ${tba === 1 ? "does" : "do"} not have a room assigned yet.` + (tba > secs.length / 2 ? " Rooms for upcoming semesters are often assigned close to the start of classes." : ""));
    const bl = {}; secs.forEach(s => { const k = s.b || "Not read"; bl[k] = (bl[k] || 0) + (s.e || 0); });
    const bks = Object.keys(bl).sort((a, b) => bl[b] - bl[a]);
    add(p, "h2", "Registrations by building");
    hbar(box(p), bks, bks.map(k => bl[k]), {colors: bks.map(k => k === "Online" ? C.gold : ["Not assigned yet", "Not read", "Not listed"].includes(k) ? "#6F6F6F" : C.blue), xLabel: "Registrations"});
    const subj = bySubject(secs, ORDER()).map(r => r.s);
    add(p, "h2", "Registrations by building and subject");
    heat(box(p), bks, subj, bks.map(b => subj.map(s => sum(secs.filter(x => (x.b || "Not read") === b && x.s === s).map(x => x.e)))), {legend: "Registrations", rowHeight: 30});
    if (!inRoom.length) return;
    const rooms = [...new Set(inRoom.map(s => s.r))].sort((a, b) => sum(inRoom.filter(s => s.r === b).map(s => s.e)) - sum(inRoom.filter(s => s.r === a).map(s => s.e)));
    add(p, "h2", "How busy each room is, by time of day"); add(p, "p", "Number of class meetings per week in each room and time block (a Mon-Wed-Fri class counts 3).", "cap");
    const blocks = DATA.blocks.filter(b => inRoom.some(s => s.blk === b));
    heat(box(p), rooms, blocks, rooms.map(r => blocks.map(b => sum(inRoom.filter(s => s.r === r && s.blk === b).map(s => s.d.length)))), {fmt: ".0f", legend: "Meetings per week", color: C.purple, rowHeight: 26});
    add(p, "h2", "Registrations in each room, by day");
    const days = DATA.weekdays.filter(d => inRoom.some(s => s.d.includes(d)));
    heat(box(p), rooms, days, rooms.map(r => days.map(d => sum(inRoom.filter(s => s.r === r && s.d.includes(d)).map(s => s.e)))), {legend: "Registrations", rowHeight: 26});
    add(p, "h2", "Seats filled in each room");
    hbar(box(p), rooms, rooms.map(r => { const x = inRoom.filter(s => s.r === r); const c = sum(x.map(s => s.cap)); return c ? sum(x.map(s => s.e)) / c * 100 : null; }), {fmt: ".0f", suffix: "%", xLabel: "Seats filled"});
    add(p, "h2", "One room's week");
    const sel = h("select"); rooms.forEach(r => sel.appendChild(h("option", {value: r}, esc(r)))); p.appendChild(sel);
    const wk = box(p);
    const drawRoom = () => { wk.innerHTML = ""; const x = inRoom.filter(s => s.r === sel.value), ds = DATA.weekdays.filter(d => x.some(s => s.d.includes(d)));
      heat(wk, DATA.blocks, ds, DATA.blocks.map(b => ds.map(d => { const v = x.filter(s => s.blk === b && s.d.includes(d)); return v.length ? sum(v.map(s => s.e)) : null; })),
        {text: DATA.blocks.map(b => ds.map(d => x.filter(s => s.blk === b && s.d.includes(d)).map(s => `${s.c}-${s.sec}`).join(" "))), legend: "Registrations", rowHeight: 34, missing: "Free"}); };
    sel.onchange = drawRoom; drawRoom();
    add(p, "h2", "Room schedule");
    table(p, inRoom.slice().sort((a, b) => a.r.localeCompare(b.r)), [{k: "b", label: "Building"}, {k: "r", label: "Room"}, {k: "m", label: "Meets"}, {k: "c", label: "Course"}, {k: "sec", label: "Section"}, {k: "t", label: "Title"}, {k: "e", label: "Enrolled", num: true}, {k: "cap", label: "Limit", num: true}]);
  },
  "Changes"(p) {
    const t = T(); if (!t.prev) { add(p, "div", "Changes appear after the second collection.", "note"); return; }
    const now = afiseSections(t), prev = t.prev_sections; add(p, "h2", `What changed from ${fmtDay(t.prev)} to ${fmtDay(t.latest)}`);
    const by = {}, g = sj => by[sj] || (by[sj] = {changed: [], added: [], removed: [], b: 0, e: 0});
    now.forEach(s => { const sj = s.s, x = g(sj); x.e += s.e || 0;
      if (!prev[s.n]) { x.added.push({c: s.c, sec: s.sec, t: s.t, e: s.e, cap: s.cap}); return; }
      x.b += prev[s.n][0] || 0;
      if (prev[s.n][0] !== s.e || prev[s.n][1] !== s.cap || prev[s.n][2] !== s.st)
        x.changed.push({c: s.c, sec: s.sec, t: s.t, b: prev[s.n][0], e: s.e, d: (s.e || 0) - (prev[s.n][0] || 0), cap: s.cap, st: prev[s.n][2] !== s.st ? `${prev[s.n][2]} → ${s.st}` : ""}); });
    const nowN = new Set(now.map(s => s.n));
    Object.entries(prev).forEach(([n, v]) => { const sj = (v[3] || "").split(" ")[0];
      if (!nowN.has(n) && state.subjects.includes(sj)) { const x = g(sj); x.b += v[0] || 0; x.removed.push({c: v[3], sec: v[4], t: v[5], e: v[0], cap: v[1]}); } });
    Object.values(by).forEach(x => x.changed.sort((a, b) => Math.abs(b.d) - Math.abs(a.d)));
    const rows = Object.entries(by).map(([sj, x]) => ({s: sj, b: x.b, e: x.e, d: x.e - x.b, k: x.changed.length + x.added.length + x.removed.length})).filter(r => r.k)
      .sort((a, b) => Math.abs(b.d) - Math.abs(a.d) || b.k - a.k);
    if (!rows.length) {
      add(p, "div", `<b>No enrollment, limit, or status changes in this window</b><p>Between ${esc(fmtDay(t.prev))} and ${esc(fmtDay(t.latest))}, all tracked sections stayed the same. Explore longer-term movement in Growth or compare against past semesters.</p><div class="empty-actions"><button type="button" data-go-btn="Growth">Open Growth →</button><button type="button" data-go-btn="Compare semesters">Compare semesters</button><button type="button" data-go-btn="All sections">Browse all sections</button></div>`, "empty-state");
      p.querySelectorAll("[data-go-btn]").forEach(b => b.onclick = () => SHOW && SHOW(b.dataset.goBtn));
      return;
    }
    const tot = rows.reduce((x, r) => x + r.k, 0);
    add(p, "p", `<b>${tot}</b> class${tot === 1 ? "" : "es"} changed in <b>${rows.length}</b> subject${rows.length === 1 ? "" : "s"}. <b>Click a subject</b> to see exactly which classes changed.`, "cap");
    changedSubjectsTable(p, rows, sj => changesModal(t, sj, by[sj], `${fmtDay(t.prev)} → ${fmtDay(t.latest)}`));
  },
  "All sections"(p) {
    const t = T(), secs = afiseSections(t).map(s => ({...s, f: s.cap ? s.e / s.cap : null, dd: t.prev_sections[s.n] ? (s.e || 0) - (t.prev_sections[s.n][0] || 0) : null}));
    let fSt = "All", fMod = "All";
    const bar = h("div", {class: "tbl-toolbar"});
    const q = h("input", {type: "search", placeholder: "Search course, title, instructor, room…"});
    const stWrap = h("div", {class: "fchips"});
    const sts = ["All", ...["Open", "Wait List", "Closed"].filter(x => secs.some(r => r.st === x))];
    const mods = ["All", ...["In person", "Online", "Hybrid"].filter(x => secs.some(r => (r.mod || formatOf(r.m)) === x))];
    const modWrap = h("div", {class: "fchips"});
    const count = h("span", {class: "fcount"});
    const dl = h("button", {}, "↓ Download CSV");
    bar.append(q, stWrap, mods.length > 2 ? modWrap : "", count, dl);
    p.appendChild(bar);
    const cols = [{k: "c", label: "Course"}, {k: "sec", label: "Sec"}, {k: "n", label: "Class #"}, {k: "t", label: "Title"}, {k: "ins2", label: "Instructor"}, {k: "st", label: "Status"}, {k: "e", label: "Enrolled", num: true}, {k: "cap", label: "Limit", num: true}, {k: "f", label: "Fill", bar: true}, {k: "dd", label: "Δ Last", num: true, fmt: v => v == null ? "" : signed(v)}, {k: "m", label: "Meets"}, {k: "loc", label: "Room"}, {k: "sess", label: "Session"}];
    const tb = table(p, secs.slice(), cols);
    const apply = () => {
      const s = q.value.trim().toLowerCase();
      tb.rows.length = 0;
      secs.filter(r => {
        if (fSt !== "All" && r.st !== fSt) return false;
        if (fMod !== "All" && (r.mod || formatOf(r.m)) !== fMod) return false;
        return !s || [r.c, r.t, r.ins2, r.loc, r.m, r.n].join(" ").toLowerCase().includes(s);
      }).forEach(r => tb.rows.push(r));
      count.textContent = `Showing ${tb.rows.length} of ${secs.length} sections`;
      tb.draw();
    };
    stWrap.innerHTML = sts.map(x => `<button type="button" class="fchip${x === "All" ? " on" : ""}" data-v="${esc(x)}">${esc(x)}</button>`).join("");
    stWrap.querySelectorAll("button").forEach(b => b.onclick = () => { fSt = b.dataset.v; stWrap.querySelectorAll("button").forEach(o => o.classList.toggle("on", o === b)); apply(); });
    if (mods.length > 2) {
      modWrap.innerHTML = mods.map(x => `<button type="button" class="fchip${x === "All" ? " on" : ""}" data-v="${esc(x)}">${esc(x)}</button>`).join("");
      modWrap.querySelectorAll("button").forEach(b => b.onclick = () => { fMod = b.dataset.v; modWrap.querySelectorAll("button").forEach(o => o.classList.toggle("on", o === b)); apply(); });
    }
    q.oninput = apply;
    apply();
    dl.onclick = () => { const head = cols.map(c => c.label); const lines = [head.join(",")].concat(tb.rows.map(r => cols.map(c => `"${String(r[c.k] == null ? "" : r[c.k]).replace(/"/g, '""')}"`).join(",")));
      const a = h("a", {href: URL.createObjectURL(new Blob([lines.join("\n")], {type: "text/csv"})), download: `${t.slug}-sections.csv`}); a.click(); };
  },
  "Compare semesters"(p) {
    const subs = state.subjects;
    add(p, "h2", "Registrations by subject in each semester"); add(p, "p", "A registration is one seat taken in one section, so a student taking three of these courses counts three times. The public class search does not show how many distinct students there are. Each semester's latest collection is shown; a semester still registering will keep rising.", "cap");
    const ck = add(p, "div", "", "cap");
    ck.innerHTML = `Winter and Summer are left out by default, since they are much smaller than Fall and Spring. Tick a box to include them.<br>
      <label><input type="checkbox" id="cmpW" ${state.inclWinter ? "checked" : ""}> Include Winter</label> &nbsp;
      <label><input type="checkbox" id="cmpS" ${state.inclSummer ? "checked" : ""}> Include Summer</label>`;
    const redo = () => { state.inclWinter = ck.querySelector("#cmpW").checked; state.inclSummer = ck.querySelector("#cmpS").checked;
      p.innerHTML = ""; RENDER["Compare semesters"](p); };
    ck.querySelector("#cmpW").onchange = redo; ck.querySelector("#cmpS").onchange = redo;
    const keep = n => !((n.startsWith("Winter") && !state.inclWinter) || (n.startsWith("Summer") && !state.inclSummer));
    const ts = DATA.terms.slice().reverse().filter(t => keep(t.name));
    heat(box(p), subs, ts.map(t => t.name), subs.map(s => ts.map(t => sum(t.sections.filter(x => x.s === s).map(x => x.e)))), {legend: "Registrations", rowHeight: 34});
    add(p, "h2", "Total registrations in each semester");
    hbar(box(p), ts.map(t => t.name), ts.map(t => sum(t.sections.filter(x => subs.includes(x.s)).map(x => x.e))), {highlight: [state.term], xLabel: "Registrations, selected subjects"});
    if (ts.length >= 2) {
      add(p, "h2", "Difference between two semesters");
      add(p, "p", "Pick any two semesters. Each line joins the two registration counts for a subject; the number on the right is the change from the first to the second (blue up, orange down). A semester still registering is shown as it stands today.", "cap");
      const names = ts.map(t => t.name);
      if (!names.includes(state.diffA)) state.diffA = names[names.length - 2];
      if (!names.includes(state.diffB)) state.diffB = names[names.length - 1];
      const pick = add(p, "div", "", "cap");
      const opts = v => names.map(n => `<option${n === v ? " selected" : ""}>${esc(n)}</option>`).join("");
      pick.innerHTML = `First semester <select id="dA">${opts(state.diffA)}</select> &nbsp; Second semester <select id="dB">${opts(state.diffB)}</select>`;
      const holder = box(p);
      const draw = () => {
        holder.innerHTML = "";
        const A = ts.find(t => t.name === state.diffA), B = ts.find(t => t.name === state.diffB);
        const v = t => subs.map(s => sum(t.sections.filter(x => x.s === s).map(x => x.e)));
        const va = v(A), vb = v(B);
        chart(holder, "dumbbell", {labels: ["Total", ...subs], a: [sum(va), ...va], b: [sum(vb), ...vb], aName: A.name, bName: B.name,
          aColor: C.purple, bColor: C.gold, upColor: C.blue, downColor: C.orange, fmt: ",.0f"}, 34 + 36 * (subs.length + 1) + 40);
      };
      pick.querySelector("#dA").onchange = e => { state.diffA = e.target.value; draw(); };
      pick.querySelector("#dB").onchange = e => { state.diffB = e.target.value; draw(); };
      draw();
    }
    add(p, "h2", "Final registrations of past semesters");
    const fin = ts.filter(t => t.final);
    if (!fin.length) add(p, "p", "Each semester's final numbers are recorded once, the morning after its last class day.", "cap");
    else {
      add(p, "p", "Taken once, the morning after each semester's last class day.", "cap");
      heat(box(p), subs, fin.map(t => t.name), subs.map(s => fin.map(t => t.final.subj[s] || 0)), {legend: "Final registrations", color: C.purple, rowHeight: 34});
      if (fin.length >= 2) { add(p, "h2", "Final registrations by subject, semester to semester");
        line(box(p), fin.map(t => t.name), subs.map(s => ({label: s, color: SUBJ_COLORS[s], values: fin.map(t => t.final.subj[s] || 0)})), {categories: true, yLabel: "Final registrations"}); }
    }
  },
  "PHIS & PHIT"(p) {
    const t = T(), secs = t.sections.filter(s => DATA.extra[s.s]);
    if (!secs.length) { add(p, "div", `No PHIS or PHIT sections collected for ${t.name} yet.`, "note"); return; }
    const x = totals(secs), subj = bySubject(secs, Object.keys(DATA.extra));
    const pref = prevMainTerm(t, y => (y.sections || []).some(s => DATA.extra[s.s])), pv = {};
    if (pref) { const rx = totals(pref.sections.filter(s => DATA.extra[s.s]));
      pv.e = vsHtml(x.enrolled, rx.enrolled, pref, pref.latest, "registrations"); pv.cap = vsHtml(x.capacity, rx.capacity, pref, pref.latest, "seats");
      pv.s = vsHtml(x.sections, rx.sections, pref, pref.latest, "sections"); }
    const uk = t.uni ? t.uni.dates.length - 1 : -1;
    const ch = sum(subj.map(r => r.ch)), uT = uk >= 0 ? t.uni.university[uk] : 0, uC = uk >= 0 && t.uni.uni_ch ? t.uni.uni_ch[uk] : null;
    // Compact single-row purple KPI strip (all 5 metrics in one row, zero wasted height)
    const cards = [
      ["PHIS & PHIT", fmt(x.enrolled), "Not in AFISE / CoB", pv.e],
      ["Seats filled", pct(x.fill), `${fmt(x.capacity)} seats`, pv.cap],
      ["Sections", x.sections, `${x.open} open · ${x.closed} closed`, pv.s],
    ];
    if (uT) {
      cards.push(["Uni share", (x.enrolled / uT * 100).toFixed(1) + "%", `of ${fmt(uT)} reg`, ""]);
      cards.push(["Credit hrs", fmt(Math.round(ch)), uC ? `${(ch / uC * 100).toFixed(1)}% of uni` : "", ""]);
    }
    const k = add(p, "div", "", "kpis ph-compact");
    k.innerHTML = cards.map(([l, v, d, e]) => `<div class="kpi ph"><div class="l">${l}</div><div class="v">${v}</div><div class="d">${d}</div>${e || ""}</div>`).join("");
    glanceTable(p, t, subj, "PHIS and PHIT at a glance");
    const [a, b] = cols2(p);
    add(a, "h2", "Registrations by subject"); hbar(box(a), subj.map(r => r.s), subj.map(r => r.enrolled), {colors: subj.map(r => SUBJ_COLORS[r.s]), xLabel: "Registrations"});
    add(b, "h2", "Registrations by course"); const cs = byCourse(secs).sort((m, n) => n.enrolled - m.enrolled);
    hbar(box(b), cs.map(c => c.c), cs.map(c => c.enrolled), {colors: cs.map(c => SUBJ_COLORS[c.s]), xLabel: "Registrations"});
    if (t.dates.length >= 2) { add(p, "h2", "PHIS and PHIT registrations over time");
      line(box(p), t.dates, Object.keys(DATA.extra).filter(s => t.subj[s]).map(s => ({label: s, color: SUBJ_COLORS[s], values: t.subj[s].e, annotate: "latest"})), {yLabel: "Registrations"}); }
    add(p, "h2", "PHIS and PHIT sections");
    table(p, secs, [{k: "c", label: "Course"}, {k: "sec", label: "Section"}, {k: "t", label: "Title"}, {k: "ins2", label: "Instructor"}, {k: "st", label: "Status"}, {k: "e", label: "Enrolled", num: true}, {k: "cap", label: "Limit", num: true}, {k: "m", label: "Meets"}, {k: "loc", label: "Room"}]);
  },
  "AFISE Faculty"(p) {
    const t = T(), sel = state.subjects.slice();
    const inSel = s => sel.includes(s.s);
    const TBA_RE = /staff|to be announced|\btba\b/i, isTba = ins => !(ins || "").trim() || TBA_RE.test(ins);
    // Build complete university-wide section index per named instructor (deduplicated; hourly data preferred)
    const uniAll = buildUniFacIndex(t);
    const inSecsOf = n => t.sections.filter(s => inSel(s) && (n === t.tba ? isTba(s.ins) : (s.ins || "").trim() === n));
    const names = [...new Set(t.sections.filter(inSel).map(s => isTba(s.ins) ? t.tba : (s.ins || "").trim()))]
      .sort((a, b) => (a === t.tba) - (b === t.tba) || sum(inSecsOf(b).map(x => x.e)) - sum(inSecsOf(a).map(x => x.e)));
    const uniTotal = Object.values(uniAll).reduce((acc, arr) => acc + sum(arr.map(x => x.e)), 0);
    const afiseTotal = sum(t.sections.filter(inSel).map(x => x.e));
    add(p, "p", `Every instructor teaching in the selected AFISE subjects (${sel.join(", ")}) in ${t.name}. <b>AFISE totals stay strictly scoped to AFISE</b>; each tile also shows the instructor's <b>all-classes university total</b> (matching University Faculty Search) when they teach outside AFISE. <b>Click any card</b> to view all classes they teach.`, "cap");
    add(p, "div", SAME_NAME_NOTE + " Names marked in red teach two classes at overlapping times, a sign that they are two people.", "note same-name");
    const grid = add(p, "div", "", "faccards");
    const modTxt = ss => ["In person", "Online", "Hybrid"].map(m => [m, ss.filter(s => s.mod === m).length]).filter(([, n]) => n).map(([m, n]) => `${n} ${m.toLowerCase()}`).join(" · ");
    const tileData = names.map(n => {
      const inRows = inSecsOf(n).map(x => ({s: x.s, cat: x.cat, title: x.t, sec: x.sec, comp: x.st || "", meet: x.m, mod: x.mod || formatOf(x.m), e: x.e || 0, cap: x.cap || 0, n: x.n ? String(x.n) : "", ins: n, scope: "AFISE"}));
      const allRows = n === t.tba ? inRows : (uniAll[n] || inRows).map(r => ({...r, scope: sel.includes(r.s) ? "AFISE" : "Outside AFISE"}));
      const outRows = allRows.filter(r => r.scope !== "AFISE");
      const xIn = {e: sum(inRows.map(r => r.e)), cap: sum(inRows.map(r => r.cap)), n: inRows.length};
      const xAll = {e: sum(allRows.map(r => r.e)), cap: sum(allRows.map(r => r.cap)), n: allRows.length};
      const clash = n === t.tba ? null : maybeTwoPeople(allRows.map(r => ({s: r.s, cat: r.cat, sec: r.sec, meet: r.meet})));
      return {n, inRows, allRows, outRows, xIn, xAll, clash, subj: [...new Set(allRows.map(r => r.s))].sort()};
    });
    if (!names.includes(state.fac)) state.fac = null;
    grid.innerHTML = tileData.map((d, i) => {
      const hasOut = d.outRows.length > 0;
      const outSubj = [...new Set(d.outRows.map(r => r.s))].sort().join(", ");
      return `<button type="button" class="faccard${d.n === state.fac ? " on" : ""}" data-i="${i}">` +
        `<b>${esc(d.n)}</b>` +
        `<span><b>In AFISE:</b> ${fmt(d.xIn.e)} reg · ${d.xIn.n} sec${d.xIn.n === 1 ? "" : "s"} · ${pctTxt(d.xIn.e, d.xIn.cap)} filled</span>` +
        (hasOut ? `<span class="fac-uni"><b>All classes:</b> ${fmt(d.xAll.e)} reg · ${d.xAll.n} secs <em class="fac-out">+${d.outRows.length} ${esc(outSubj)}</em></span>` : `<span class="fac-same">All classes: ${d.subj.join(", ")}</span>`) +
        `<span class="mod">${modTxt(d.allRows)}</span>` +
        `${d.clash ? '<span class="two">⚠ May be two people with this name</span>' : ""}</button>`;
    }).join("");
    grid.querySelectorAll(".faccard").forEach(b => b.onclick = () => {
      const d = tileData[+b.dataset.i];
      state.fac = d.n;
      grid.querySelectorAll(".faccard").forEach(c => c.classList.toggle("on", c === b));
      scopedFacultyModal(t, d, "AFISE", afiseTotal, uniTotal, t.dates.length >= 2 && t.fac_daily[d.n] ? {dates: t.dates, values: t.fac_daily[d.n]} : null);
    });
  },
  "Data health"(p) {
    add(p, "h2", "Collection status"); add(p, "p", "Classes are read from Bowie State's class search every morning and night; a failed collection keeps the last good data and is retried two hours later.", "cap");
    const rows = Object.entries(DATA.terms_meta).sort((a, b) => termKey(b[0]) - termKey(a[0]))
      .map(([n, i]) => ({n, posted: i.available ? "Yes" : "Not yet", checked: i.last_checked || "", last: i.last_snapshot ? fmtDay(i.last_snapshot) : "", sections: i.sections, fin: i.final_stamp ? fmtDay(i.final_stamp) : ""}));
    table(p, rows, [{k: "n", label: "Semester"}, {k: "posted", label: "Classes posted"}, {k: "checked", label: "Last checked"}, {k: "last", label: "Last collection"}, {k: "sections", label: "AFISE sections", num: true}, {k: "fin", label: "Final recorded"}]);
    if (DATA.chat_url) {
      add(p, "h2", "Ask AI use");
      add(p, "p", "How often people open the chat and ask questions, by day, and where they started: the question box, the Ask AI tab on the right edge, or an “Ask AI about this” button in a pop-up. Only counts are kept: no questions, names or addresses.", "cap");
      const box = add(p, "div", "Loading…", "note");
      fetch(DATA.chat_url + "/usage").then(r => r.json()).then(u => {
        const days = {};
        for (const [k, n] of Object.entries(u)) {
          const [d, site, ev, sr] = k.split("|"); if (site !== "afise") continue;
          const r = days[d] = days[d] || {d, open_box: 0, open_tab: 0, open_ctx: 0, ask: 0, ask_box: 0};
          if (ev === "open") r[sr === "box" ? "open_box" : sr === "ctx" ? "open_ctx" : "open_tab"] += n;
          if (ev === "ask") { r.ask += n; if (sr === "box") r.ask_box += n; }
        }
        const rows = Object.values(days).sort((a, b) => b.d.localeCompare(a.d)).map(r => ({...r, day: fmtDay(r.d)}));
        box.remove();
        if (!rows.length) { add(p, "div", "No chats counted yet. Counting started Dec 25, 2026.", "note"); return; }
        table(p, rows.slice(0, 30), [{k: "day", label: "Day"}, {k: "open_box", label: "Opened from the question box", num: true},
          {k: "open_tab", label: "Opened from the Ask AI tab", num: true}, {k: "open_ctx", label: "Opened from \"Ask AI about this\"", num: true}, {k: "ask", label: "Questions asked", num: true},
          {k: "ask_box", label: "Questions started in the box", num: true}]);
      }).catch(() => { box.textContent = "Usage counts could not be loaded right now."; });
    }
    const lr = DATA.last_run || {};
    if (lr.date) add(p, "div", `Last run: ${fmtDay(lr.date)} (${lr.mode || "daily"}), collected ${(lr.collected || []).join(", ") || "nothing new"}.` + ((lr.failed || []).length ? ` Failed: ${lr.failed.join(", ")}; a retry is scheduled.` : ""), (lr.failed || []).length ? "note warn" : "note ok");
  },
};

// ---------- College pages ----------
const kpiHtml = (rows, hl) => rows.map(([l, v, d, extra], i) => `<div class="kpi${hl && i ? " hl" : ""}"><div class="l">${esc(l)}</div><div class="v">${v}</div><div class="d">${d && d.h ? d.h : esc(d)}</div>${extra || ""}</div>`).join("");
Object.assign(RENDER, {
  "Colleges"(p) {
    const t = T();
    add(p, "h2", `Colleges · ${t.name}`);
    add(p, "p", "Select a college to open its workspace in the sidebar — overview, growth, courses, schedule, rooms, changes, all sections, semester comparisons, and faculty across all of its programs. Add future colleges in one config entry.", "cap");
    let q = "";
    if (COLLEGES.length > 1) {
      const bar = add(p, "div", "", "dir-toolbar");
      const inp = add(bar, "input", "", "fq"); inp.type = "search"; inp.placeholder = "Filter colleges or programs…";
      inp.oninput = () => { q = inp.value.trim().toLowerCase(); draw(); };
    }
    const grid = add(p, "div", "", "deptcards");
    const draw = () => {
      const shown = COLLEGES.filter(([c, full]) => !q || (c + " " + full + " " + ((DATA.colleges || {})[c] || []).join(" ")).toLowerCase().includes(q));
      grid.innerHTML = shown.map(([c]) => {
        const codes = (DATA.colleges || {})[c] || [], x = totals(cobAll(t).filter(s => codes.includes(s.s))), u = cobUni(t, codes), k = u ? u.dates.length - 1 : -1;
        const share = k >= 0 && u.tot_e[k] ? ` · ${(u.e[k] / u.tot_e[k] * 100).toFixed(1)}% of the university` : "";
        return `<button type="button" class="deptcard" data-c="${esc(c)}"><span class="dir-pill">${codes.length} programs</span><b>${esc(c)}</b>` +
          `<span class="progs">${codes.map(s => `<span title="${esc(progName(s))}">${esc(s)}</span>`).join("")}</span>` +
          `<span>${fmt(x.enrolled)} registrations · ${x.sections} sections · ${pct(x.fill)} filled${share}</span>${dayChg(t, codes)}${colChg(t, codes)}<span class="go">Open ${esc(c)} →</span></button>`;
      }).join("") || `<div class="note">No colleges match your filter.</div>`;
      grid.querySelectorAll(".deptcard").forEach(b => b.onclick = () => {
        const c = COLLEGES.find(([k]) => k === b.dataset.c);
        if (c) SHOW(lastIn["col:" + c[0]] || c[2][0]);
      });
    };
    draw();
  },
  "College overview"(p) {
    const t = T(), sel = cobSel(), lab = cobLabel(sel), secs = cobSections(t), subj = bySubject(secs, sel);
    const note = cobNote(t); if (note) add(p, "div", note, "note");
    const u = cobUni(t, sel), k = u ? u.dates.length - 1 : -1;
    let shareTrend = null;
    if (k >= 0 && u.dates.length >= 2) {
      const sh = u.dates.map((_, i) => u.tot_e[i] ? u.e[i] / u.tot_e[i] * 100 : null);
      const chs = u.tot_ch ? u.dates.map((_, i) => u.tot_ch[i] ? u.ch[i] / u.tot_ch[i] * 100 : null) : null;
      shareTrend = q => {
        line(box(q), u.dates, [{label: "Share of registrations", color: C.gold, values: sh}, ...(chs && chs.some(v => v != null) ? [{label: "Share of credit hours", color: C.magenta, values: chs}] : [])],
          {yLabel: `${lab} share of the university`, fmt: ".1f", suffix: "%", height: 260});
        const cp = cobCapped(u, sel);
        if (cp.length) add(q, "p", `Collections before Dec 25, 2026 (${cp.join(", ")}) read only the first 50 results of each subject, so a jump on Dec 25 can be a fuller count rather than new registrations.`, "cap");
      };
    }
    subTabs(p, "college-overview", [["Summary", p => { CINSIGHT.classList.add("sum"); p.appendChild(CINSIGHT); }],
    ["Share of the university", p => {
    add(p, "h2", "The College of Business within the whole university");
    if (k < 0) add(p, "p", "University-wide registrations appear here after the first all-subjects collection for this semester.", "cap");
    else {
      const sh = u.dates.map((_, i) => u.tot_e[i] ? u.e[i] / u.tot_e[i] * 100 : null);
      const chs = u.tot_ch ? u.dates.map((_, i) => u.tot_ch[i] ? u.ch[i] / u.tot_ch[i] * 100 : null) : null;
      const [ca, cb] = cols2(p), [vsE, vsC] = shareVs(t, x => cobShares(x, sel)), vv = valsVs(t, x => cobVals(x, sel));
      add(ca, "h3", "Registrations");
      add(ca, "div", "", "kpis").innerHTML = kpiHtml([["University registrations", fmt(u.tot_e[k]), `every subject, ${u.dates[k]}`, vv.ue],
        [`${lab} registrations`, fmt(u.e[k]), `${sel.length} program${sel.length === 1 ? "" : "s"}`, vv.ae], [`${lab} share`, sh[k] == null ? "n/a" : sh[k].toFixed(1) + "%", "of all registrations at Bowie State", vsE]], true);
      hbar(box(ca), [lab, "Rest of the university"], [u.e[k], u.tot_e[k] - u.e[k]], {colors: [C.gold, "#6f6f6f"], xLabel: "Registrations", rowHeight: 34});
      if (chs && chs[k] != null) {
        add(cb, "h3", "Credit hours");
        add(cb, "div", "", "kpis").innerHTML = kpiHtml([["University credit hours", fmt(u.tot_ch[k]), "seats taken x course units, all subjects", vv.uc],
          [`${lab} credit hours`, fmt(u.ch[k]), `${sel.length} program${sel.length === 1 ? "" : "s"}`, vv.ac], [`${lab} share of credit hours`, chs[k].toFixed(1) + "%", "of all credit hours at Bowie State", vsC]], true);
        hbar(box(cb), [lab, "Rest of the university"], [u.ch[k], u.tot_ch[k] - u.ch[k]], {colors: [C.gold, "#6f6f6f"], xLabel: "Student credit hours", rowHeight: 34});
      }
      add(p, "p", "The share compares the college's programs with every subject at Bowie State on the same all-subjects collection, so both numbers come from one count. The tiles at the top use the newest section counts.", "cap");
    }
    }],
    ["Share over time", p => {
      add(p, "h2", `${lab} share of the university over time`);
      if (shareTrend) shareTrend(p);
      else add(p, "p", k >= 0 ? `The share over time appears once the university has been collected on two days this semester (currently ${u.dates.length} day: ${u.dates[0]}).` : "The share over time appears once the university has been collected on two days this semester.", "cap");
      add(p, "h2", `${lab} registration change over time`);
      if (k >= 0) {
        const cp = cobCapped(u, sel);
        regChangeCharts(p, u.dates, u.e, lab, {color: C.gold, note: cp.length ? `Collections before Dec 25, 2026 (${cp.join(", ")}) read only the first 50 results of each subject, so a jump on Dec 25 can reflect a fuller count.` : ""});
      } else add(p, "p", "Registration change appears once the university has been collected on two days this semester.", "cap");
    }],
    ["Program map", p => {
      if (!subj.length) { add(p, "div", "No program is selected.", "note"); return; } subjectMap(p, mapRows(subj), "the college", "program"); }],
    ["Programs at a glance", p => glanceTable(p, t, subj, "Every College of Business program at a glance",
      {uT: k >= 0 ? u.tot_e[k] : null, uC: k >= 0 && u.tot_ch ? u.tot_ch[k] : null, secsOf: cobSecs, noun: "program"})],
    ["Programs", p => {
    if (!subj.length) { add(p, "div", "No program is selected.", "note"); return; }
    // every program of the college on its own, largest first
    const ps = subj.slice().sort((x, y) => y.enrolled - x.enrolled), names = ps.map(r => r.s), cols = ps.map(r => SUBJ_COLORS[r.s]);
    const [a, b] = cols2(p);
    add(a, "h2", "Registrations by program");
    hbar(box(a), names, ps.map(r => r.enrolled), {colors: cols, xLabel: "Registrations", rowHeight: 30});
    add(b, "h2", "Credit hours by program");
    hbar(box(b), names, ps.map(r => Math.round(r.ch)), {colors: cols, xLabel: "Credit hours", rowHeight: 30});
    add(p, "p", ps.map(r => `<b>${esc(r.s)}</b> ${esc(progName(r.s))}`).join(" · "), "cap");
    }],
    ["By program", p => {
    if (!subj.length) { add(p, "div", "No program is selected.", "note"); return; }
    const [a, b] = cols2(p);
    add(a, "h2", "Registrations by program"); hbar(box(a), subj.map(r => r.s), subj.map(r => r.enrolled), {colors: subj.map(r => SUBJ_COLORS[r.s]), xLabel: "Registrations"});
    add(b, "h2", "Share of seats filled by program"); hbar(box(b), subj.map(r => r.s), subj.map(r => r.fill == null ? null : r.fill * 100), {suffix: "%", fmt: ".0f", colors: subj.map(r => SUBJ_COLORS[r.s]), xLabel: "Seats filled"});
    const [c, d] = cols2(p);
    add(c, "h2", "Student credit hours by program"); add(c, "p", "Seats taken times course units: the workload measure departments are usually judged on.", "cap");
    hbar(box(c), subj.map(r => r.s), subj.map(r => r.ch), {colors: subj.map(r => SUBJ_COLORS[r.s]), xLabel: "Credit hours"});
    add(d, "h2", "Sections by status");
    const sts = ["Open", "Wait List", "Closed"].filter(st => secs.some(s => s.st === st));
    heat(box(d), subj.map(r => r.s), sts, subj.map(r => sts.map(st => secs.filter(s => s.s === r.s && s.st === st).length)), {fmt: ".0f", legend: "Sections", color: C.purple, rowHeight: 34});
    }],
    ]);
  },
  "College growth"(p) {
    const t = T(), uh = t.uni_hist, sel = cobSel().filter(s => uh && uh.e[s]);
    if (!uh || uh.dates.length < 2 || !sel.length) { add(p, "div", `Growth charts fill in from the second all-subjects collection of ${t.name}. Each day adds a point.`, "note"); return; }
    const dates = uh.dates, ser = sel.map(s => ({s, v: uh.e[s].map(v => v || 0)})), totalS = dates.map((_, i) => sum(ser.map(x => x.v[i])));
    const gains = ser.map(x => ({s: x.s, g: x.v[x.v.length - 1] - x.v[0]})).sort((a, b) => b.g - a.g);
    add(p, "p", "Every point is one all-subjects collection day, so all programs are counted the same way and on the same day.", "cap");
    const cp = cobCapped(cobUni(t, sel), sel);
    if (cp.length) add(p, "div", `Collections before Dec 25, 2026 (${cp.join(", ")}) read only the first 50 results of each subject, so some programs were undercounted then; part of the rise into Dec 25 is a fuller count, not new registrations.`, "note");
    add(p, "p", `<b>Since ${shortDay(dates[0])}, seats taken in the College of Business in ${t.name} changed by ${signed(totalS[totalS.length - 1] - totalS[0])}.</b> Fastest growing: ${gains[0].s} (${signed(gains[0].g)}); slowest: ${gains[gains.length - 1].s} (${signed(gains[gains.length - 1].g)}).`);
    add(p, "h2", "Registrations over time, by program");
    line(box(p), dates, ser.map(x => ({label: x.s, color: SUBJ_COLORS[x.s], values: x.v, annotate: "latest"})), {yLabel: "Registrations"});
    add(p, "h2", "Total registrations, all selected programs");
    line(box(p), dates, [{label: "College of Business", color: C.blue, values: totalS}], {yLabel: "Registrations"});
    add(p, "h2", "Registrations gained or lost each day"); add(p, "p", "Blue: registrations added since the previous collection. Orange: registrations dropped. Each row is a program.", "cap");
    heat(box(p), ser.map(x => x.s), dates.slice(1).map(shortDay), ser.map(x => x.v.slice(1).map((v, i) => v - x.v[i])), {fmt: "+,.0f", signed: true, legend: "Change", rowHeight: 34, extremes: true});
    const [a, b] = cols2(p);
    add(a, "h2", "Credit hours over time");
    line(box(a), dates, sel.map(s => ({label: s, color: SUBJ_COLORS[s], values: (uh.ch[s] || []).map(v => Math.round(v || 0)), annotate: "latest"})), {yLabel: "Credit hours"});
    add(b, "h2", "Each program's share of the college");
    line(box(b), dates, ser.map(x => ({label: x.s, color: SUBJ_COLORS[x.s], values: x.v.map((v, i) => totalS[i] ? v / totalS[i] * 100 : null), annotate: "latest"})), {fmt: ".0f", suffix: "%", yLabel: "Share of registrations"});
    const [c, d] = cols2(p);
    add(c, "h2", "Sections over time");
    line(box(c), dates, sel.filter(s => uh.sec && uh.sec[s]).map(s => ({label: s, color: SUBJ_COLORS[s], values: uh.sec[s], annotate: "latest"})), {yLabel: "Sections"});
    add(d, "h2", "The college's share of the university");
    const u = cobUni(t, sel);
    line(box(d), dates, [{label: "Registrations", color: C.gold, values: dates.map((_, i) => u.tot_e[i] ? u.e[i] / u.tot_e[i] * 100 : null)},
      {label: "Credit hours", color: C.magenta, values: dates.map((_, i) => u.tot_ch && u.tot_ch[i] ? u.ch[i] / u.tot_ch[i] * 100 : null)}], {fmt: ".1f", suffix: "%", yLabel: "Share of the university"});
    // Courses that moved the most since each section's previous check
    const prev = (t.college || {}).prev || {}, pc = {};
    Object.values(prev).forEach(v => { if (sel.includes((v[3] || "").split(" ")[0])) pc[v[3]] = (pc[v[3]] || 0) + (v[0] || 0); });
    if (Object.keys(pc).length) {
      const now = byCourse(cobSections(t)), seen = new Set(now.map(c => c.c));
      const moves = [...now.map(c => ({c: c.c, d: c.enrolled - (pc[c.c] || 0)})), ...Object.keys(pc).filter(c => !seen.has(c)).map(c => ({c, d: -pc[c]}))].filter(m => m.d !== 0).sort((a, b) => b.d - a.d);
      const movers = moves.filter(m => m.d > 0).slice(0, 10).concat(moves.filter(m => m.d < 0).slice(-8));
      if (movers.length) { add(p, "h2", "Courses that gained or lost the most since the last check");
        hbar(box(p), movers.map(m => m.c), movers.map(m => m.d), {signed: true, colors: movers.map(m => m.d > 0 ? C.blue : C.orange), xLabel: "Change in registrations"}); }
    }
    add(p, "h2", "Compared with past semesters at the same point");
    const first = (t.info || {}).first_class_day;
    const curves = DATA.terms.filter(o => o.info && o.info.first_class_day && o.uni_hist && o.uni_hist.dates.length >= 2);
    if (first && curves.length >= 2) {
      const dbs = (fd, d) => Math.round((new Date(fd) - new Date(d.slice(0, 10))) / 864e5);
      const xs = [...new Set(curves.flatMap(o => o.uni_hist.dates.map(d => dbs(o.info.first_class_day, d))))].sort((a, b) => b - a);
      line(box(p), xs.map(String), curves.map((o, i) => { const m = {}; o.uni_hist.dates.forEach((d, j) => { m[dbs(o.info.first_class_day, d)] = sum(sel.map(s => ((o.uni_hist.e[s] || [])[j]) || 0)); });
        return {label: o.name, color: [C.blue, C.magenta, C.gold, C.purple, C.orange][i % 5], values: xs.map(x => m[x] == null ? null : m[x])}; }), {categories: true, yLabel: "Registrations"});
      add(p, "p", `Each line is a semester's College of Business seats taken by days before its classes start; ${t.name} is ${dbs(first, dates[dates.length - 1])} days before its first class.`, "cap");
    } else add(p, "p", "This view compares semesters at the same number of days before classes start. It fills in as more semesters are collected from registration onward.", "cap");
  },
  "College courses": scoped("Courses"),
  "College schedule": scoped("Schedule"),
  "College rooms": scoped("Rooms"),
  "College sections": scoped("All sections"),
  "College changes"(p) {
    const t = T(), c = t.college || {}, prev = c.prev || {}, sel = cobSel(), src = c.src || {};
    if (!Object.keys(prev).length) { add(p, "div", "Changes appear after the second collection.", "note"); return; }
    const now = cobSections(t);
    const hw = t.prev ? `${fmtDay(t.prev)} → ${fmtDay(t.latest)}` : "", uw = c.uni_prev_date ? `${c.uni_prev_date} → ${t.uni_secs_date || ""}` : "";
    const whenOf = sj => src[sj] === "university" ? uw : hw;
    add(p, "h2", "What changed since the last check");
    const fb = sel.filter(s => src[s] === "university"), hr = sel.filter(s => src[s] !== "university");
    add(p, "p", [hr.length && hw ? `${hr.join(", ")}: hourly checks ${hw}.` : "", fb.length && uw ? `${fb.join(", ")}: all-subjects collections ${uw}.` : ""].filter(Boolean).join(" "), "cap");
    const by = {}, g = sj => by[sj] || (by[sj] = {changed: [], added: [], removed: [], b: 0, e: 0});
    now.forEach(s => { const sj = s.s, x = g(sj); x.e += s.e || 0;
      if (!prev[s.n]) { x.added.push({c: s.c, sec: s.sec, t: s.t, e: s.e, cap: s.cap}); return; }
      x.b += prev[s.n][0] || 0;
      if (prev[s.n][0] !== s.e || prev[s.n][1] !== s.cap || prev[s.n][2] !== s.st)
        x.changed.push({c: s.c, sec: s.sec, t: s.t, b: prev[s.n][0], e: s.e, d: (s.e || 0) - (prev[s.n][0] || 0), cap: s.cap, st: prev[s.n][2] !== s.st ? `${prev[s.n][2]} → ${s.st}` : ""}); });
    const nowN = new Set(now.map(s => s.n));
    Object.entries(prev).forEach(([n, v]) => { const sj = (v[3] || "").split(" ")[0];
      if (!nowN.has(n) && sel.includes(sj)) { const x = g(sj); x.b += v[0] || 0; x.removed.push({c: v[3], sec: v[4], t: v[5], e: v[0], cap: v[1]}); } });
    Object.values(by).forEach(x => x.changed.sort((a, b) => Math.abs(b.d) - Math.abs(a.d)));
    const rows = Object.entries(by).map(([sj, x]) => ({s: sj, b: x.b, e: x.e, d: x.e - x.b, k: x.changed.length + x.added.length + x.removed.length})).filter(r => r.k)
      .sort((a, b) => Math.abs(b.d) - Math.abs(a.d) || b.k - a.k);
    if (!rows.length) { add(p, "div", `<b>No enrollment, limit, or status changes in this window</b><p>Every College of Business section stayed the same since the previous check. Check Growth or Compare Semesters for longer-term trends.</p><div class="empty-actions"><button type="button" data-go-btn="College growth">Open Growth →</button><button type="button" data-go-btn="College semesters">Compare Semesters</button><button type="button" data-go-btn="College sections">Browse All Sections</button></div>`, "empty-state"); p.querySelectorAll("[data-go-btn]").forEach(b => b.onclick = () => SHOW && SHOW(b.dataset.goBtn)); return; }
    const tot = rows.reduce((x, r) => x + r.k, 0);
    add(p, "p", `<b>${tot}</b> class${tot === 1 ? "" : "es"} changed in <b>${rows.length}</b> program${rows.length === 1 ? "" : "s"}. <b>Click a program</b> to see exactly which classes changed.`, "cap");
    const [a, b] = cols2(p);
    add(a, "h3", "Biggest changes by program");
    hbar(box(a), rows.map(r => r.s), rows.map(r => r.d), {xLabel: "Change in registrations", rowHeight: 26, signed: true, colors: rows.map(r => r.d >= 0 ? C.blue : C.orange)});
    add(b, "h3", "Every program that changed");
    changedSubjectsTable(b, rows, sj => changesModal(t, sj, by[sj], whenOf(sj)));
  },
  "College semesters"(p) {
    const sel = cobSel();
    add(p, "h2", "College of Business registrations in each semester");
    add(p, "p", "Each semester's latest all-subjects collection, so every program is counted the same way. A registration is one seat taken in one section; a semester still registering will keep rising.", "cap");
    const ck = add(p, "div", "", "cap");
    ck.innerHTML = `Winter and Summer are left out by default, since they are much smaller than Fall and Spring. Tick a box to include them.<br>
      <label><input type="checkbox" id="ccW" ${state.inclWinter ? "checked" : ""}> Include Winter</label> &nbsp;
      <label><input type="checkbox" id="ccS" ${state.inclSummer ? "checked" : ""}> Include Summer</label>`;
    const redo = () => { state.inclWinter = ck.querySelector("#ccW").checked; state.inclSummer = ck.querySelector("#ccS").checked; p.innerHTML = ""; RENDER["College semesters"](p); };
    ck.querySelector("#ccW").onchange = redo; ck.querySelector("#ccS").onchange = redo;
    const keep = n => !((n.startsWith("Winter") && !state.inclWinter) || (n.startsWith("Summer") && !state.inclSummer));
    const ts = DATA.terms.slice().reverse().filter(t => t.uni_hist && t.uni_hist.dates.length && keep(t.name));
    if (!ts.length) { add(p, "div", "Semester totals appear after the first all-subjects collection.", "note"); return; }
    const last = t => t.uni_hist.dates.length - 1, val = (t, s, k = "e") => Math.round(((t.uni_hist[k][s] || [])[last(t)]) || 0);
    const capd = t => (t.uni_hist.capped[t.uni_hist.dates[last(t)]] || []).filter(s => sel.includes(s));
    heat(box(p), sel, ts.map(t => t.name), sel.map(s => ts.map(t => val(t, s))), {legend: "Registrations", rowHeight: 34});
    const [a, b] = cols2(p);
    add(a, "h3", "Total registrations");
    hbar(box(a), ts.map(t => t.name + (capd(t).length ? " *" : "")), ts.map(t => sum(sel.map(s => val(t, s)))), {highlight: [state.term], xLabel: "Registrations, selected programs", rowHeight: 30});
    add(b, "h3", "Total credit hours");
    hbar(box(b), ts.map(t => t.name + (capd(t).length ? " *" : "")), ts.map(t => sum(sel.map(s => val(t, s, "ch")))), {highlight: [state.term], xLabel: "Credit hours, selected programs", rowHeight: 30, colors: ts.map(() => C.magenta)});
    const flagged = ts.filter(t => capd(t).length);
    if (flagged.length) add(p, "p", "* Collected before Dec 25, 2026, when only the first 50 results of each subject were read: " + flagged.map(t => `${t.name} (${capd(t).join(", ")})`).join("; ") + " may be undercounted.", "cap");
    if (ts.length >= 2) {
      add(p, "h2", "Difference between two semesters");
      add(p, "p", "Pick any two semesters. Each line joins the two registration counts for a program; the number on the right is the change from the first to the second (blue up, orange down).", "cap");
      const names = ts.map(t => t.name);
      if (!names.includes(state.cdA)) state.cdA = names[names.length - 2];
      if (!names.includes(state.cdB)) state.cdB = names[names.length - 1];
      const pick = add(p, "div", "", "cap");
      const opts = v => names.map(n => `<option${n === v ? " selected" : ""}>${esc(n)}</option>`).join("");
      pick.innerHTML = `First semester <select id="cdA">${opts(state.cdA)}</select> &nbsp; Second semester <select id="cdB">${opts(state.cdB)}</select>`;
      const holder = box(p);
      const draw = () => {
        holder.innerHTML = "";
        const A = ts.find(t => t.name === state.cdA), B = ts.find(t => t.name === state.cdB);
        const va = sel.map(s => val(A, s)), vb = sel.map(s => val(B, s));
        chart(holder, "dumbbell", {labels: ["Total", ...sel], a: [sum(va), ...va], b: [sum(vb), ...vb], aName: A.name, bName: B.name,
          aColor: C.purple, bColor: C.gold, upColor: C.blue, downColor: C.orange, fmt: ",.0f"}, 34 + 36 * (sel.length + 1) + 40);
      };
      pick.querySelector("#cdA").onchange = e => { state.cdA = e.target.value; draw(); };
      pick.querySelector("#cdB").onchange = e => { state.cdB = e.target.value; draw(); };
      draw();
    }
    add(p, "h2", "Final registrations of past semesters");
    const fin = ts.filter(t => t.final), fs = sel.filter(s => fin.some(t => t.final.subj[s] != null));
    if (!fin.length || !fs.length) add(p, "p", "Each semester's final numbers are recorded once, the morning after its last class day, for every program the hourly collection reads.", "cap");
    else {
      add(p, "p", "Taken once, the morning after each semester's last class day, from the hourly collection." + (fs.length < sel.length ? ` ${sel.filter(s => !fs.includes(s)).join(", ")} ${sel.length - fs.length === 1 ? "has" : "have"} no final count yet; finals start once the hourly collection reads ${sel.length - fs.length === 1 ? "it" : "them"}.` : ""), "cap");
      heat(box(p), fs, fin.map(t => t.name), fs.map(s => fin.map(t => t.final.subj[s] || 0)), {legend: "Final registrations", color: C.purple, rowHeight: 34});
    }
  },
  "College faculty"(p) {
    const t = T(), src = (t.college || {}).src || {}, sel = cobSel(), secs = cobSections(t);
    const uniAll = buildUniFacIndex(t);
    const rows = secs.map(x => ({s: x.s, cat: x.cat, title: x.t, sec: x.sec, comp: x.st || "", meet: x.m, mod: x.mod || formatOf(x.m), e: x.e || 0, cap: x.cap || 0, n: x.n ? String(x.n) : "",
      ins: !(x.ins || "").trim() || FAC_TBA_RE.test(x.ins) ? FAC_TBA : x.ins.trim()}));
    const {fl} = groupFaculty(rows), named = fl.filter(f => f.n !== FAC_TBA);
    const cobTotal = sum(rows.map(r => r.e));
    const uniTotal = Object.values(uniAll).reduce((acc, arr) => acc + sum(arr.map(x => x.e)), 0);
    add(p, "h2", `College of Business faculty · ${t.name}`);
    if (!rows.length) { add(p, "div", "No College of Business sections are listed for this semester yet.", "note"); return; }
    add(p, "p", `Every instructor teaching in the selected College of Business programs (${sel.join(", ")}): <b>${fmt(named.length)}</b> instructors. <b>College of Business totals stay strictly scoped to those programs</b>; each tile also shows the instructor's <b>all-classes university total</b> (matching University Faculty Search) when they teach outside the college. <b>Click any card</b> to view all classes they teach.`, "cap");
    add(p, "div", SAME_NAME_NOTE + " Names marked in red teach two classes at overlapping times, a sign that they are two people.", "note same-name");
    const modTxt = ss => ["In person", "Online", "Hybrid"].map(m => [m, ss.filter(s => s.mod === m).length]).filter(([, n]) => n).map(([m, n]) => `${n} ${m.toLowerCase()}`).join(" · ");
    const tileData = fl.map(f => {
      const inRows = f.rows.map(r => ({...r, scope: "College of Business"}));
      const allRows = f.n === FAC_TBA ? inRows : (uniAll[f.n] || inRows).map(r => ({...r, scope: sel.includes(r.s) ? "College of Business" : "Outside CoB"}));
      const outRows = allRows.filter(r => r.scope !== "College of Business");
      const xIn = {e: sum(inRows.map(r => r.e)), cap: sum(inRows.map(r => r.cap)), n: inRows.length};
      const xAll = {e: sum(allRows.map(r => r.e)), cap: sum(allRows.map(r => r.cap)), n: allRows.length};
      const clash = f.n === FAC_TBA ? null : maybeTwoPeople(allRows.map(r => ({s: r.s, cat: r.cat, sec: r.sec, meet: r.meet})));
      return {n: f.n, inRows, allRows, outRows, xIn, xAll, clash, subj: [...new Set(allRows.map(r => r.s))].sort(), hourly: [...f.subj].every(s => src[s] !== "university")};
    });
    const grid = add(p, "div", "", "faccards");
    grid.innerHTML = tileData.map((d, i) => {
      const hasOut = d.outRows.length > 0;
      const outSubj = [...new Set(d.outRows.map(r => r.s))].sort().join(", ");
      return `<button type="button" class="faccard" data-i="${i}">` +
        `<b>${esc(d.n)}</b>` +
        `<span><b>In CoB:</b> ${fmt(d.xIn.e)} reg · ${d.xIn.n} sec${d.xIn.n === 1 ? "" : "s"} · ${pctTxt(d.xIn.e, d.xIn.cap)} filled</span>` +
        (hasOut ? `<span class="fac-uni"><b>All classes:</b> ${fmt(d.xAll.e)} reg · ${d.xAll.n} secs <em class="fac-out">+${d.outRows.length} ${esc(outSubj)}</em></span>` : `<span class="fac-same">All classes: ${d.subj.join(", ")}</span>`) +
        `<span class="mod">${modTxt(d.allRows)}</span>` +
        `${d.clash ? '<span class="two">⚠ May be two people with this name</span>' : ""}</button>`;
    }).join("");
    grid.querySelectorAll(".faccard").forEach(c => c.onclick = () => {
      grid.querySelectorAll(".faccard").forEach(o => o.classList.toggle("on", o === c));
      const d = tileData[+c.dataset.i];
      scopedFacultyModal(t, d, "College of Business", cobTotal, uniTotal,
        d.hourly && d.n !== FAC_TBA && ((t.college || {}).fac_daily || {})[d.n] ? {dates: t.dates, values: t.college.fac_daily[d.n]} : null);
    });
  },
});

// ---------- navigation, routing, Home dashboard & quick jump ----------
const lastIn = {}; // remembers last page visited inside each college/department
const DEPT_META = DATA.departments || {};
const DEPTS = [
  ["AFISE", (DEPT_META["AFISE"] || {}).full_name || "Accounting, Business Information Systems, Data Analytics, Economics, Finance and Information Systems",
   ["Overview", "Growth", "Courses", "Schedule", "Rooms", "Changes", "All sections", "Compare semesters", "AFISE Faculty", "PHIS & PHIT"],
   (DEPT_META["AFISE"] || {}).college || COB],
];
const COLLEGES = [
  [COB, COB_CODES.map(progName).join(", "),
   ["College overview", "College growth", "College courses", "College schedule", "College rooms", "College changes", "College sections", "College semesters", "College faculty"]],
];
const ICONS = {
  home: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 10.5 12 3l9 7.5"/><path d="M5 10v9a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-9"/></svg>',
  map: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="11" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="18" width="7" height="3" rx="1"/></svg>',
  table: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 4v16"/></svg>',
  clock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
  trend: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/></svg>',
  pulse: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12h4l3-7 4 14 3-7h4"/></svg>',
  compare: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 20V10M12 20V4M6 20v-6"/></svg>',
  users: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/></svg>',
  book: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>',
  room: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 21h18"/><path d="M5 21V7l7-4 7 4v14"/><path d="M9 9h1M14 9h1M9 13h1M14 13h1"/></svg>',
  layers: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 2 9 5-9 5-9-5 9-5z"/><path d="m3 12 9 5 9-5"/><path d="m3 17 9 5 9-5"/></svg>',
  shield: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="m9 12 2 2 4-4"/></svg>',
  pie: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12A9 9 0 1 1 12 3v9z"/><path d="M22 12A10 10 0 0 0 12 2v10z"/></svg>',
  health: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>',
};
const LABEL = {
  "Home": "Dashboard Home",
  "University enrollment": "Overview & Map",
  "Subjects at a glance": "All Subjects",
  "University schedule": "Schedule",
  "University changes": "Changes",
  "University semesters": "Compare Semesters",
  "Faculty search": "Faculty Search",
  "Subject group": "Combine Programs",
  "Colleges": "All Colleges",
  "Departments": "All Departments",
  "College overview": "Overview",
  "College growth": "Growth",
  "College courses": "Courses",
  "College schedule": "Schedule",
  "College rooms": "Rooms",
  "College changes": "Changes",
  "College sections": "All Sections",
  "College semesters": "Compare Semesters",
  "College faculty": "Faculty",
  "All sections": "All Sections",
  "Compare semesters": "Compare Semesters",
  "AFISE Faculty": "Faculty",
  "Data health": "Data Health",
};
const PAGE_DESC = {
  "Home": "Executive snapshot across Bowie State University, College of Business, and AFISE — pick any view to dive deeper.",
  "University enrollment": "Whole-university enrollment totals, credit hours, and an interactive map of every subject offered this semester.",
  "Subjects at a glance": "Every Bowie State subject in one searchable, sortable table. Click any row to open its classes and sections.",
  "University schedule": "When classes meet across the week university-wide, including AFISE's share of each hour.",
  "University changes": "Subject-by-subject and class-by-class movement since the previous full all-subjects collection.",
  "University semesters": "Compare registrations and credit hours across semesters for every subject at the university.",
  "Faculty search": "Find any instructor teaching this semester and inspect their sections, delivery format, and fill rates.",
  "College overview": "College of Business headline metrics, share of the university, program map, and fill rates by program.",
  "College growth": "Daily registration trends, credit hours, section counts, and top moving courses across College of Business programs.",
  "College courses": "Course levels, fill heat maps, largest courses, class sizes, full sections, and low-enrollment scheduled sections.",
  "College schedule": "Meeting day and time heat maps across College of Business programs.",
  "College rooms": "Building and room usage across College of Business sections (where rooms are assigned).",
  "College changes": "Sections that changed enrollment, capacity, or status since the last check.",
  "College sections": "Filterable, searchable, downloadable table of every College of Business section.",
  "College semesters": "Compare College of Business programs across Fall, Spring, and optional Winter/Summer terms.",
  "College faculty": "Every instructor teaching in selected College of Business programs — showing both College of Business counts and total university-wide load.",
  "Overview": "AFISE headline metrics, share of the university, program map, and breakdown by subject.",
  "Growth": "Daily registration growth, drops, seat fill rates, and biggest moving courses in AFISE.",
  "Courses": "Course pipeline by level, fill heat map for every course, largest courses, class sizes, and full/small sections.",
  "Schedule": "Meeting day and hour heat maps to spot busy times and cross-subject overlap.",
  "Rooms": "Room utilization by building, day, and time block, plus individual room schedules.",
  "Changes": "AFISE sections whose enrollment, capacity, or status changed since the last check.",
  "All sections": "Filterable, searchable, downloadable table of every AFISE section.",
  "Compare semesters": "Compare AFISE subjects across semesters with dumbbell diffs and final historical counts.",
  "AFISE Faculty": "Every instructor teaching in selected AFISE subjects — showing both AFISE counts and total university-wide load.",
  "PHIS & PHIT": "Public Health Informatics (PHIS) and PHIT — reported separately and never counted in AFISE totals.",
  "Subject group": "Combine any set of Bowie State subjects to inspect their joint registrations, credit hours, trends, and faculty.",
  "Data health": "Live collection status per semester, last run details, and anonymous Ask AI usage counts.",
  "University": "All Bowie State university-wide reports.",
  "Colleges": "Browse college-level dashboards.",
  "Departments": "Browse department-level dashboards.",
};
const ROUTES = {
  "Home": "home",
  "University": "university",
  "University enrollment": "university/overview",
  "Subjects at a glance": "university/subjects",
  "University schedule": "university/schedule",
  "University changes": "university/changes",
  "University semesters": "university/semesters",
  "Faculty search": "university/faculty",
  "Colleges": "colleges",
  "College overview": "college/overview",
  "College growth": "college/growth",
  "College courses": "college/courses",
  "College schedule": "college/schedule",
  "College rooms": "college/rooms",
  "College changes": "college/changes",
  "College sections": "college/sections",
  "College semesters": "college/semesters",
  "College faculty": "college/faculty",
  "Departments": "departments",
  "Overview": "afise/overview",
  "Growth": "afise/growth",
  "Courses": "afise/courses",
  "Schedule": "afise/schedule",
  "Rooms": "afise/rooms",
  "Changes": "afise/changes",
  "All sections": "afise/sections",
  "Compare semesters": "afise/semesters",
  "AFISE Faculty": "afise/faculty",
  "PHIS & PHIT": "afise/phis-phit",
  "Subject group": "tools/combine",
  "Data health": "tools/health",
};
const ROUTE_TO_TAB = Object.fromEntries(Object.entries(ROUTES).map(([k, v]) => [v, k]));

const NAV_GROUPS = [
  { id: "start", title: "Start", collapsible: false, items: [
    ["Home", "home"],
  ]},
  { id: "uni", title: "University", collapsible: true, items: [
    ["University enrollment", "map"],
    ["Subjects at a glance", "table"],
    ["University schedule", "clock"],
    ["University changes", "pulse"],
    ["University semesters", "compare"],
    ["Faculty search", "users"],
  ]},
  { id: "cob", title: "College of Business", collapsible: true, items: [
    ["College overview", "pie"],
    ["College growth", "trend"],
    ["College courses", "book"],
    ["College schedule", "clock"],
    ["College rooms", "room"],
    ["College changes", "pulse"],
    ["College sections", "table"],
    ["College semesters", "compare"],
    ["College faculty", "users"],
  ]},
  { id: "afise", title: "AFISE Dept.", collapsible: true, items: [
    ["Overview", "pie"],
    ["Growth", "trend"],
    ["Courses", "book"],
    ["Schedule", "clock"],
    ["Rooms", "room"],
    ["Changes", "pulse"],
    ["All sections", "table"],
    ["Compare semesters", "compare"],
    ["AFISE Faculty", "users"],
    ["PHIS & PHIT", "shield", "Separate"],
  ]},
  { id: "tools", title: "Tools", collapsible: true, items: [
    ["Subject group", "layers"],
    ["Data health", "health"],
  ]},
];
const ALL_NAV_TABS = Object.keys(ROUTES);
const ASKQ = {
  "Home": t => `Give me a quick executive summary of Bowie State enrollment in ${t}, including the College of Business and AFISE.`,
  "University enrollment": t => `Which subjects have the most registrations and credit hours in ${t}, and which are the fullest?`,
  "Subjects at a glance": t => `Which subjects are the fullest and which have the most empty seats in ${t}?`,
  "University schedule": t => `When do most classes meet in ${t}, and which days and times are busiest?`,
  "University changes": t => `What changed in university enrollment since the last check in ${t}?`,
  "University semesters": t => `How does ${t} compare with earlier semesters in registrations and credit hours?`,
  "Faculty search": t => `Which instructors teach the most students in ${t}?`,
  "Data health": t => `Is the enrollment data up to date, and when was it last collected?`,
  "Subject group": t => `Which programs add the most registrations and credit hours in ${t}?`,
};
const deptOf = name => (DEPTS.find(([, , ts]) => ts.includes(name)) || [null])[0];
const colOf = name => (COLLEGES.find(([, , ts]) => ts.includes(name)) || [null])[0];
const groupNameOf = name => {
  if (name === "Home") return "Home";
  if (deptOf(name)) return "AFISE Dept.";
  if (colOf(name)) return COB;
  if (name === "Subject group" || name === "Data health") return "Tools";
  return "University";
};
const closedGroups = {};

// Build the reusable filter chip rows once
const SUBJROW = h("div", {class: "filter-bar"},
  `<span class="sl">AFISE subjects</span><div class="chips" id="subjects"></div><button type="button" class="chip-reset" id="afiseReset">Select all</button>`);
const COBROW = h("div", {class: "filter-bar"},
  `<span class="sl">College of Business programs</span><div class="chips" id="cobsubjects"></div><button type="button" class="chip-reset" id="cobReset">Select all</button>`);

// Brand-new Executive Home Landing View
RENDER["Home"] = p => {
  const t = T();
  const us = (t.uni_subj || {}).rows || [];
  const uTot = sum(us.map(r => r[2])), uCap = sum(us.map(r => r[3])), uSec = sum(us.map(r => r[1]));
  const afSecs = t.sections.filter(s => s.s in DATA.subjects), af = totals(afSecs);
  const cobSecsAll = cobAll(t), cob = totals(cobSecsAll);
  const afShare = uTot ? (af.enrolled / uTot * 100).toFixed(1) + "%" : "—";
  const cobShare = uTot ? (cob.enrolled / uTot * 100).toFixed(1) + "%" : "—";
  const nIns = new Set(Object.values(t.uni_secs || {}).flatMap(a => a.map(r => r[7]).filter(n => n && !FAC_TBA_RE.test(n)))).size;
  const fullest = [...us].filter(r => r[1] >= 5 && r[3]).sort((a, b) => b[2] / b[3] - a[2] / a[3])[0];

  // Executive insight strip
  if (us.length) {
    const byE = us.slice().sort((a, b) => b[2] - a[2]).slice(0, 5);
    const ins = add(p, "div", "", "insight");
    ins.innerHTML = `<b>${esc(t.name)} Snapshot:</b> <b>${fmt(uTot)}</b> registrations across <b>${us.length}</b> subjects and <b>${fmt(uSec)}</b> sections (<b>${uCap ? Math.round(uTot / uCap * 100) + "%" : "—"}</b> of seats filled). Largest subjects: ${byE.map(r => `<b>${esc(r[0])}</b> (${fmt(r[2])})`).join(", ")}.` +
      (fullest ? ` Fullest subject (5+ sections): <b>${esc(fullest[0])}</b> (${Math.round(fullest[2] / fullest[3] * 100)}%).` : "");
  }

  // Side-by-side College of Business & AFISE cards
  const grid = add(p, "div", "", "home-hero-grid");
  const cobCard = h("section", {class: "scope-card blue"});
  cobCard.innerHTML = `
    <div class="sc-head">
      <div><span class="sc-badge">College · ${COB_CODES.length} programs</span><h2>College of Business</h2><p>All AFISE programs plus MGMT, MKTG, HURD &amp; PUAD</p></div>
    </div>
    <div class="sc-nums">
      <div class="sc-stat"><div class="l">Registrations</div><div class="v">${fmt(cob.enrolled)}</div><div class="d">${cobShare} of university</div></div>
      <div class="sc-stat"><div class="l">Seats filled</div><div class="v">${pct(cob.fill)}</div><div class="d">${fmt(cob.capacity)} seats</div></div>
      <div class="sc-stat"><div class="l">Sections</div><div class="v">${fmt(cob.sections)}</div><div class="d">${cob.courses} courses</div></div>
    </div>
    <div class="sc-fillbar" title="${pct(cob.fill)} of seats filled"><i style="width:${Math.min(100, Math.round((cob.fill || 0) * 100))}%"></i></div>
    <div class="sc-chg">${dayChg(t, COB_CODES) || ""} ${colChg(t, COB_CODES) || ""}</div>
    <div class="sc-chips">${COB_CODES.map(s => `<span title="${esc(progName(s))}">${esc(s)}</span>`).join("")}</div>
    <div class="sc-actions">
      <button type="button" class="primary" data-go="College overview">Overview →</button>
      <button type="button" data-go="College courses">Courses</button>
      <button type="button" data-go="College growth">Growth</button>
      <button type="button" data-go="College faculty">Faculty</button>
    </div>`;
  const afCard = h("section", {class: "scope-card"});
  const afRef = prevMainTerm(t, y => (y.sections || []).some(s => s.s in DATA.subjects));
  let afChg = "";
  if (afRef) {
    const rx = totals(afRef.sections.filter(s => s.s in DATA.subjects));
    const sn = afiseShares(t, AFISE_CODES), sp = afiseShares(afRef, AFISE_CODES);
    afChg = chgLine(afRef, [chgChip(af.enrolled, rx.enrolled, "registrations", "registration"), chgChip(af.sections, rx.sections, "sections", "section", false), sn && sp ? shareChip(sn[0], sp[0]) : ""]);
  }
  afCard.innerHTML = `
    <div class="sc-head">
      <div><span class="sc-badge">Department · ${AFISE_CODES.length} subjects</span><h2>AFISE Department</h2><p>Accounting, BUIS, Data Analytics, Economics, Finance &amp; INSS</p></div>
    </div>
    <div class="sc-nums">
      <div class="sc-stat"><div class="l">Registrations</div><div class="v">${fmt(af.enrolled)}</div><div class="d">${afShare} of university</div></div>
      <div class="sc-stat"><div class="l">Seats filled</div><div class="v">${pct(af.fill)}</div><div class="d">${fmt(af.capacity)} seats</div></div>
      <div class="sc-stat"><div class="l">Sections</div><div class="v">${fmt(af.sections)}</div><div class="d">${af.courses} courses</div></div>
    </div>
    <div class="sc-fillbar" title="${pct(af.fill)} of seats filled"><i style="width:${Math.min(100, Math.round((af.fill || 0) * 100))}%"></i></div>
    <div class="sc-chg">${dayChg(t, AFISE_CODES) || ""} ${afChg}</div>
    <div class="sc-chips">${AFISE_CODES.map(s => `<span title="${esc(DATA.subjects[s] || "")}">${esc(s)}</span>`).join("")}</div>
    <div class="sc-actions">
      <button type="button" class="primary" data-go="Overview">Overview →</button>
      <button type="button" data-go="Courses">Courses</button>
      <button type="button" data-go="All sections">All Sections</button>
      <button type="button" data-go="AFISE Faculty">Faculty</button>
    </div>`;
  grid.append(cobCard, afCard);
  grid.querySelectorAll("[data-go]").forEach(b => b.onclick = () => SHOW(b.dataset.go));

  // Categorized quick explorer directory
  add(p, "h2", "Explore all views");
  add(p, "p", "Everything is organized in the sidebar on the left, or press Ctrl+K anytime to jump directly to any page, subject, course, or instructor.", "cap");
  const cats = [
    ["Enrollment & Subjects", [
      ["University enrollment", "Overview & Subject Map", `${us.length || 0} subjects sized by registrations or credit hours`],
      ["Subjects at a glance", "All Subjects Table", "Sortable table with university shares & class pop-ups"],
      ["Subject group", "Combine Programs", "Drag & drop any subjects to measure their combined share"],
    ]],
    ["Schedules & Rooms", [
      ["University schedule", "University Schedule", "Busiest days and hours across all Bowie State classes"],
      ["Schedule", "AFISE Schedule", "Hourly overlap grid across AFISE, PHIS & PHIT"],
      ["Rooms", "AFISE Rooms", "Building & room usage by day and time block"],
    ]],
    ["Changes & History", [
      ["University changes", "University Changes", "Daily subject-by-subject and section movement"],
      ["University semesters", "Compare University Terms", `${DATA.terms.length} semesters side by side`],
      ["Growth", "AFISE Growth", "Daily trends, drops, fill rates, and biggest movers"],
    ]],
    ["People & System Health", [
      ["Faculty search", "University Faculty Search", nIns ? `Search all ${fmt(nIns)} instructors this semester` : "Find any instructor"],
      ["PHIS & PHIT", "PHIS & PHIT (Separate)", "Public Health Informatics reported apart from AFISE"],
      ["Data health", "Data Health & Status", "Collection timestamps, retries, and Ask AI usage"],
    ]],
  ];
  const dg = add(p, "div", "", "dir-grid");
  dg.innerHTML = cats.map(([title, items]) => `
    <div class="dir-card"><h3>${esc(title)}</h3><div class="dir-links">
      ${items.map(([tab, label, desc]) => `<button type="button" class="dir-link" data-go="${esc(tab)}"><div><b>${esc(label)}</b><span>${esc(desc)}</span></div><span class="dl-arr">→</span></button>`).join("")}
    </div></div>`).join("");
  dg.querySelectorAll("[data-go]").forEach(b => b.onclick = () => SHOW(b.dataset.go));
};

// Auto-enhance any rendered pane: wrap standalone chart iframes in .chart-card,
// organize long multi-chart pages into single-screen tabbed sections (with a 1-click "Show all" toggle),
// and keep a sticky jump bar only if a page still has 3+ untabbed h2 headings.
const TAB_PRESETS = {
  "Growth": [
    {label: "Trends", match: /over time, by subject|total registrations/i},
    {label: "Daily change", match: /gained or lost/i},
    {label: "Fill & share", match: /seats filled|share of all/i},
    {label: "Status & history", match: /open, wait-listed|past semesters/i},
  ],
  "College growth": [
    {label: "Trends", match: /over time, by program|total registrations/i},
    {label: "Daily change", match: /gained or lost/i},
    {label: "Credit & share", match: /credit hours|share of the college|sections over time|share of the university/i},
    {label: "Past semesters", match: /past semesters/i},
  ],
  "Courses": [
    {label: "Level & sizes", match: /course level|graduate share|class sizes/i},
    {label: "Course fill map", match: /seats filled in each course/i},
    {label: "Largest courses", match: /largest courses/i},
    {label: "Full & small", match: /full or wait-listed|small sections/i},
  ],
  "College courses": [
    {label: "Level & sizes", match: /course level|graduate share|class sizes/i},
    {label: "Course fill map", match: /seats filled in each course/i},
    {label: "Largest courses", match: /largest courses/i},
    {label: "Full & small", match: /full or wait-listed|small sections/i},
  ],
  "Schedule": [
    {label: "Day & time", match: /when classes meet|meeting days by subject/i},
    {label: "Hourly overlap", match: /has classes in session/i},
    {label: "Peak & format", match: /busiest hours|scheduled vs online/i},
  ],
  "College schedule": [
    {label: "Day & time", match: /when classes meet|meeting days by subject/i},
    {label: "Hourly overlap", match: /has classes in session/i},
    {label: "Peak & format", match: /busiest hours|scheduled vs online/i},
  ],
  "University schedule": [
    {label: "By subject", match: /has classes in session/i},
    {label: "Busiest hours", match: /busiest hours/i},
    {label: "AFISE share", match: /share of the classes/i},
  ],
  "Rooms": [
    {label: "Buildings", match: /by building/i},
    {label: "Room usage", match: /how busy each room|registrations in each room|seats filled in each room/i},
    {label: "One room's week", match: /one room/i},
    {label: "Room schedule", match: /room schedule/i},
  ],
  "College rooms": [
    {label: "Buildings", match: /by building/i},
    {label: "Room usage", match: /how busy each room|registrations in each room|seats filled in each room/i},
    {label: "One room's week", match: /one room/i},
    {label: "Room schedule", match: /room schedule/i},
  ],
  "Compare semesters": [
    {label: "Totals", match: /registrations by subject|total registrations/i},
    {label: "Compare two", match: /difference between/i},
    {label: "Finals", match: /final registrations/i},
  ],
  "College semesters": [
    {label: "Totals", match: /registrations in each|total registrations|total credit/i},
    {label: "Compare two", match: /difference between/i},
    {label: "Finals", match: /final registrations/i},
  ],
  "University semesters": [
    {label: "Totals", match: /university registrations/i},
    {label: "Compare two", match: /difference between/i},
  ],
  "PHIS & PHIT": [
    {label: "At a glance", match: /at a glance/i},
    {label: "Charts & trend", match: /registrations by|over time/i},
    {label: "All sections", match: /sections$/i},
  ],
};
const VIEW_ALL = {};
function tabifyPane(pane, name) {
  const preset = TAB_PRESETS[name];
  if (!preset || pane.dataset.tabbed) return;
  const kids = [...pane.children];
  // Group top-level elements into logical h2 chunks (keeping any leading controls/KPIs above the tabs)
  const lead = [], chunks = [];
  let cur = null;
  kids.forEach(el => {
    const h2 = el.tagName === "H2" ? el : (el.classList.contains("cols") ? el.querySelector("h2") : null);
    if (h2) {
      cur = {text: h2.textContent.trim(), nodes: [el]};
      chunks.push(cur);
    } else if (cur) {
      cur.nodes.push(el);
    } else {
      lead.push(el);
    }
  });
  if (chunks.length < 2) return;
  const buckets = preset.map(p => ({label: p.label, nodes: []}));
  chunks.forEach(ch => {
    const idx = preset.findIndex(p => p.match.test(ch.text));
    const target = buckets[idx >= 0 ? idx : 0];
    target.nodes.push(...ch.nodes);
  });
  const active = buckets.filter(b => b.nodes.length > 0);
  if (active.length < 2) return;

  pane.dataset.tabbed = "1";
  const row = h("div", {class: "tab-head-row"});
  const bar = h("div", {class: "mtabs", role: "tablist", "aria-label": `${name} sections`});
  const toggle = h("button", {type: "button", class: "view-toggle"});
  row.append(bar, toggle);
  const panels = active.map(b => {
    const d = h("div", {class: "tsec-pane", role: "tabpanel", "data-tlabel": b.label});
    b.nodes.forEach(n => d.appendChild(n));
    return d;
  });
  const key = "page:" + name;
  const btns = active.map((b, i) => {
    const btn = h("button", {type: "button", class: "tab", role: "tab"}, esc(b.label));
    btn.onclick = () => select(i);
    btn.onkeydown = e => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        const j = (i + (e.key === "ArrowRight" ? 1 : active.length - 1)) % active.length;
        select(j); btns[j].focus();
      }
    };
    bar.appendChild(btn);
    return btn;
  });
  const select = i => {
    SUBTAB[key] = i;
    panels.forEach((pn, j) => pn.classList.toggle("on", j === i));
    btns.forEach((bt, j) => {
      bt.classList.toggle("on", j === i);
      bt.setAttribute("aria-selected", j === i ? "true" : "false");
    });
  };
  const syncMode = () => {
    const all = !!VIEW_ALL[name];
    pane.classList.toggle("show-all", all);
    bar.style.display = all ? "none" : "";
    toggle.textContent = all ? "⊞ Tabbed view" : "▤ Show all on one page";
  };
  toggle.onclick = () => { VIEW_ALL[name] = !VIEW_ALL[name]; syncMode(); };
  // Re-attach cleanly: lead controls first, then tab bar, then tab panels
  if (lead.length) lead[lead.length - 1].after(row);
  else pane.prepend(row);
  let after = row;
  panels.forEach(pn => { after.after(pn); after = pn; });
  select(Math.min(SUBTAB[key] || 0, active.length - 1));
  syncMode();
}

function enhancePane(pane) {
  // Wrap direct iframe charts inside .chart-card containers for clean framing
  pane.querySelectorAll("iframe.chart").forEach(f => {
    if (f.parentElement && f.parentElement.classList.contains("chart-card")) return;
    if (f.closest(".cols > div")) return;
    const par = f.parentElement;
    if (par && par.tagName === "DIV" && !par.className && par.children.length === 1) {
      par.classList.add("chart-card");
    }
  });
  // Group long multi-chart pages into single-screen tabs (zero scrolling, zero lost info!)
  tabifyPane(pane, state.tab);
  // Build sticky Jump to section bar only if this view isn't tabbed and still has 3+ h2 headings
  const slot = document.getElementById("jumpBarSlot");
  slot.innerHTML = "";
  if (pane.dataset.tabbed) return;
  const hs = [...pane.querySelectorAll("h2")].filter(el => el.offsetParent !== null || !el.closest(".mpane"));
  if (hs.length >= 3 && state.tab !== "Home") {
    const bar = h("nav", {class: "jump-bar", "aria-label": "Jump to section"});
    bar.innerHTML = `<span class="jump-lbl">Jump to</span>`;
    hs.forEach((hd, i) => {
      const id = "sec-" + i + "-" + hd.textContent.toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 32);
      hd.id = id;
      const raw = hd.textContent.replace(/^\d+\.\s*/, "").replace(/·.*$/, "").replace(/\([^)]*\)\s*$/, "").trim();
      const short = raw.length > 28 ? raw.slice(0, 28).replace(/\s+\S*$/, "") + "…" : raw;
      const a = h("a", {href: "#" + (ROUTES[state.tab] || "home"), class: "jump-pill", title: hd.textContent.trim()}, esc(short));
      a.onclick = e => { e.preventDefault(); hd.scrollIntoView({behavior: "smooth", block: "start"}); };
      bar.appendChild(a);
    });
    slot.appendChild(bar);
  }
}

function buildSidebar() {
  const nav = document.getElementById("sbNav");
  nav.innerHTML = "";
  const t = T();
  const counts = {
    "Subjects at a glance": ((t.uni_subj || {}).rows || []).length || "",
    "All sections": afiseSections(t).length || "",
    "College sections": cobSections(t).length || "",
  };
  const activeCol = colOf(state.tab);
  const activeDept = deptOf(state.tab);

  const renderItem = (tab, icon, tag) => {
    const btn = h("button", {type: "button", class: "nav-item" + (state.tab === tab ? " on" : ""), "data-tab": tab},
      `${ICONS[icon] || ""}<span class="ni-lbl">${esc(LABEL[tab] || tab)}</span>${tag ? `<span class="ni-tag">${esc(tag)}</span>` : counts[tab] ? `<span class="ni-cnt">${esc(counts[tab])}</span>` : ""}`);
    if (state.tab === tab) btn.setAttribute("aria-current", "page");
    btn.onclick = () => { SHOW(tab); closeNav(); };
    return btn;
  };

  const renderScopedGroup = (gid, title, dirTab, dirLabel, orgs, activeKey, items, isCollege) => {
    const grp = h("div", {class: "nav-group" + (closedGroups[gid] ? " closed" : ""), "data-gid": gid});
    const gb = h("button", {type: "button", class: "nav-gbtn", "aria-expanded": closedGroups[gid] ? "false" : "true"},
      `<span>${esc(title)}</span><span class="ng-car" aria-hidden="true">▾</span>`);
    gb.onclick = () => {
      closedGroups[gid] = !closedGroups[gid];
      grp.classList.toggle("closed", !!closedGroups[gid]);
      gb.setAttribute("aria-expanded", closedGroups[gid] ? "false" : "true");
    };
    grp.appendChild(gb);

    const wrap = h("div", {class: "nav-items sb-scope"});
    if (activeKey) {
      // A specific college/department IS selected -> show ONLY that org's pages!
      const back = h("button", {type: "button", class: "sb-back"}, `← ${esc(dirLabel)}`);
      back.onclick = () => { SHOW(dirTab); closeNav(); };
      wrap.appendChild(back);

      const card = h("div", {class: "sb-scope-card" + (isCollege ? " col" : "")});
      if (orgs.length > 1) {
        const sel = h("select", {class: "sb-scope-sel", "aria-label": `Switch ${isCollege ? "college" : "department"}`});
        orgs.forEach(o => {
          const opt = h("option", {value: o[0]}, esc(o[0]));
          if (o[0] === activeKey) opt.selected = true;
          sel.appendChild(opt);
        });
        sel.onchange = () => {
          const target = orgs.find(o => o[0] === sel.value);
          if (target) { SHOW(lastIn[(isCollege ? "col:" : "dept:") + target[0]] || target[2][0]); closeNav(); }
        };
        card.appendChild(sel);
      } else {
        card.appendChild(h("div", {class: "sb-scope-name"}, esc(activeKey)));
      }
      const reg = isCollege
        ? totals(cobAll(t).filter(s => ((DATA.colleges || {})[activeKey] || []).includes(s.s))).enrolled
        : (activeKey === "AFISE" ? totals(t.sections.filter(s => s.s in DATA.subjects)).enrolled : 0);
      const nSubj = isCollege ? ((DATA.colleges || {})[activeKey] || []).length : ((DEPT_META[activeKey] || {}).subjects || Object.keys(DATA.subjects)).length;
      card.appendChild(h("div", {class: "sb-scope-meta"}, `${nSubj} ${isCollege ? "programs" : "subjects"} · ${fmt(reg)} reg`));
      wrap.appendChild(card);

      items.forEach(([tab, icon, tag]) => wrap.appendChild(renderItem(tab, icon, tag)));
    } else {
      // Nothing selected yet -> keep sidebar compact: directory link + selectable org list ONLY (no subpages!)
      wrap.appendChild(renderItem(dirTab, isCollege ? "layers" : "pie"));
      orgs.forEach(o => {
        const key = o[0];
        const reg = isCollege
          ? totals(cobAll(t).filter(s => ((DATA.colleges || {})[key] || []).includes(s.s))).enrolled
          : (key === "AFISE" ? totals(t.sections.filter(s => s.s in DATA.subjects)).enrolled : 0);
        const pick = h("button", {type: "button", class: "sb-pick" + (isCollege ? " col" : ""), title: `Open ${key}`},
          `<span class="sp-dot" aria-hidden="true"></span><span class="sp-lbl">${esc(key)}</span><span class="sp-cnt">${fmt(reg)}</span><span class="sp-arr" aria-hidden="true">›</span>`);
        pick.onclick = () => { SHOW(lastIn[(isCollege ? "col:" : "dept:") + key] || o[2][0]); closeNav(); };
        wrap.appendChild(pick);
      });
    }
    grp.appendChild(wrap);
    nav.appendChild(grp);
  };

  NAV_GROUPS.forEach(g => {
    if (g.id === "cob") {
      renderScopedGroup("cob", "Colleges", "Colleges", "All Colleges", COLLEGES, activeCol, g.items, true);
      return;
    }
    if (g.id === "afise") {
      renderScopedGroup("afise", "Departments", "Departments", "All Departments", DEPTS, activeDept, g.items, false);
      return;
    }
    const grp = h("div", {class: "nav-group" + (g.collapsible && closedGroups[g.id] ? " closed" : ""), "data-gid": g.id});
    if (g.id !== "start") {
      const gb = h("button", {type: "button", class: "nav-gbtn", "aria-expanded": closedGroups[g.id] ? "false" : "true"},
        `<span>${esc(g.title)}</span><span class="ng-car" aria-hidden="true">▾</span>`);
      gb.onclick = () => {
        closedGroups[g.id] = !closedGroups[g.id];
        grp.classList.toggle("closed", !!closedGroups[g.id]);
        gb.setAttribute("aria-expanded", closedGroups[g.id] ? "false" : "true");
      };
      grp.appendChild(gb);
    }
    const items = h("div", {class: "nav-items"});
    g.items.forEach(([tab, icon, tag]) => items.appendChild(renderItem(tab, icon, tag)));
    grp.appendChild(items);
    nav.appendChild(grp);
  });
}

function openNav() { document.body.classList.add("nav-open"); }
function closeNav() { document.body.classList.remove("nav-open"); }

let SHOW = null;
function renderTabs() {
  const panes = document.getElementById("panes");
  const filterSlot = document.getElementById("filterSlot");
  const uk = document.getElementById("ukpis");
  const deptbox = DEPTBOX, colbox = COLBOX;
  panes.innerHTML = "";
  const paneOf = {};
  ALL_NAV_TABS.forEach(name => {
    const pane = h("div", {class: "pane", "data-name": name});
    paneOf[name] = pane;
    panes.appendChild(pane);
  });

  const show = (name, skipHash) => {
    if (!RENDER[name]) name = "Home";
    state.tab = name;
    const dept = deptOf(name), col = colOf(name), gname = groupNameOf(name);
    const isPhis = name === "PHIS & PHIT";
    const isHome = name === "Home";
    const isUni = gname === "University";

    // Update URL hash for bookmarkable links & Back/Forward support
    const route = ROUTES[name] || "home";
    if (!skipHash && window.location.hash !== "#" + route) {
      try { history.pushState(null, "", "#" + route); } catch (e) { window.location.hash = route; }
    }

    // Remember last visited page inside this college or department
    if (col) lastIn["col:" + col] = name;
    if (dept) lastIn["dept:" + dept] = name;

    // Sidebar active state (auto-expand the group containing the current tab)
    if (name === "Colleges") closedGroups["cob"] = false;
    else if (name === "Departments") closedGroups["afise"] = false;
    else {
      const activeGrp = NAV_GROUPS.find(g => g.items.some(([tb]) => tb === name));
      if (activeGrp && closedGroups[activeGrp.id]) closedGroups[activeGrp.id] = false;
    }
    buildSidebar();

    // Breadcrumb (clickable Colleges / Departments directory links!)
    const bc = document.getElementById("breadcrumb");
    if (isHome) bc.innerHTML = `<b>Dashboard Home</b>`;
    else if (name === "Colleges") bc.innerHTML = `<a data-go="Home">Home</a><span class="sep">›</span><b>Colleges</b>`;
    else if (name === "Departments") bc.innerHTML = `<a data-go="Home">Home</a><span class="sep">›</span><b>Departments</b>`;
    else if (col) bc.innerHTML = `<a data-go="Home">Home</a><span class="sep">›</span><a data-go="Colleges">Colleges</a><span class="sep">›</span><span>${esc(col)}</span><span class="sep">›</span><b>${esc(LABEL[name] || name)}</b>`;
    else if (dept) bc.innerHTML = `<a data-go="Home">Home</a><span class="sep">›</span><a data-go="Departments">Departments</a><span class="sep">›</span><span>${esc(dept)}</span><span class="sep">›</span><b>${esc(LABEL[name] || name)}</b>`;
    else bc.innerHTML = `<a data-go="Home">Home</a><span class="sep">›</span><span>${esc(gname)}</span><span class="sep">›</span><b>${esc(LABEL[name] || name)}</b>`;
    bc.querySelectorAll("[data-go]").forEach(a => a.onclick = () => show(a.dataset.go));

    // Page title, eyebrow & description
    const ey = document.getElementById("pageEyebrow");
    ey.textContent = isHome ? `Bowie State University · ${state.term}` : `${gname} · ${state.term}`;
    ey.className = "eyebrow" + (isPhis ? " purple" : (dept || col) ? " gold" : "");
    document.getElementById("pageTitle").textContent = isHome ? "Enrollment" : (LABEL[name] || name);
    document.getElementById("pageSub").textContent = PAGE_DESC[name] || "";

    // Contextual Ask AI button in topbar
    const q = dept && !isPhis ? `How is ${dept} doing in ${state.term}? Registrations by subject, the fullest sections and the share of the university.`
            : col ? `How is the ${col} doing in ${state.term}? Registrations by program (${COB_CODES.join(", ")}), the fullest sections and its share of the university.`
            : (ASKQ[name] ? ASKQ[name](state.term) : `Tell me about ${LABEL[name] || name} in ${state.term}.`);
    document.getElementById("topAsk").innerHTML = DATA.chat_url ? `<button type="button" class="ask-ctx" data-q="${esc(q)}" title="Ask AI about this page">💬 <span class="ask-txt">Ask AI</span></button>` : "";

    // Filter chips: show ONLY on AFISE (non-PHIS) or College of Business pages
    SUBJROW.remove(); COBROW.remove();
    if (dept === "AFISE" && !isPhis) filterSlot.appendChild(SUBJROW);
    else if (col === COB) filterSlot.appendChild(COBROW);

    // Scoped KPI strip: full 4-card grid on Home & Overview pages; compact 1-line strip on all other sub-pages!
    const FULL_KPI_TABS = new Set(["Home", "University enrollment", "Overview", "College overview"]);
    const isFullKpi = FULL_KPI_TABS.has(name);
    const hasUni = uk.innerHTML.trim().length > 0;
    const showUk = (isHome || isUni) && hasUni && name !== "University changes" && name !== "University schedule";
    const showDept = dept === "AFISE" && !isPhis;
    const showCol = col === COB;
    const anyKpi = showUk || showCol || showDept;
    uk.style.display = showUk ? "" : "none";
    deptbox.style.display = showDept ? "" : "none";
    colbox.style.display = showCol ? "" : "none";

    const kpiSlot = document.getElementById("kpiSlot");
    const kpiToggle = document.getElementById("kpiToggle");
    const mainEl = document.querySelector("main");
    if (isFullKpi || !anyKpi) {
      kpiSlot.classList.remove("compact", "compact-wrap");
      if (mainEl) mainEl.classList.remove("sub-compact");
      kpiToggle.hidden = true;
    } else {
      const expanded = !!state.kpiExpanded;
      kpiSlot.classList.toggle("compact", !expanded);
      kpiSlot.classList.toggle("compact-wrap", expanded);
      if (mainEl) mainEl.classList.toggle("sub-compact", !expanded);
      kpiToggle.hidden = false;
      kpiToggle.textContent = expanded ? "Compact ▴" : "Details ▾";
      kpiToggle.setAttribute("aria-expanded", expanded ? "true" : "false");
      kpiToggle.title = expanded ? "Minimize summary strip back to one line" : "Expand full summary cards with deltas and fill bars";
      kpiToggle.onclick = () => {
        state.kpiExpanded = !state.kpiExpanded;
        const exp = !!state.kpiExpanded;
        kpiSlot.classList.toggle("compact", !exp);
        kpiSlot.classList.toggle("compact-wrap", exp);
        if (mainEl) mainEl.classList.toggle("sub-compact", !exp);
        kpiToggle.textContent = exp ? "Compact ▴" : "Details ▾";
        kpiToggle.setAttribute("aria-expanded", exp ? "true" : "false");
      };
    }

    // Insight banners stay inside their own Overview Summary sub-tabs (never duplicated above every page)
    INSIGHT.style.display = "none";
    CINSIGHT.style.display = "none";
    INSIGHT.classList.remove("sum");
    CINSIGHT.classList.remove("sum");
    if (name === "Overview") { INSIGHT.style.display = ""; }
    if (name === "College overview") { CINSIGHT.style.display = ""; }

    // Activate & lazily render pane
    Object.entries(paneOf).forEach(([n, pn]) => pn.classList.toggle("on", n === name));
    const pane = paneOf[name];
    if (!pane.dataset.done) {
      RENDER[name](pane);
      pane.dataset.done = "1";
    }
    enhancePane(pane);
    window.scrollTo({top: 0, behavior: "instant"});
  };

  SHOW = show;
  const fromHash = ROUTE_TO_TAB[(window.location.hash || "").replace(/^#\/?/, "")];
  const initial = fromHash || (RENDER[state.tab] ? state.tab : "Home");
  show(initial, true);
}

// ---------- Command Palette (Ctrl+K / /) ----------
function initCmdK() {
  const bg = document.getElementById("cmdkBg"), input = document.getElementById("cmdkIn"), list = document.getElementById("cmdkList");
  let items = [], hi = 0;
  const open = () => { bg.hidden = false; input.value = ""; build(""); input.focus(); };
  const close = () => { bg.hidden = true; };
  const build = q => {
    const qq = q.trim().toLowerCase();
    const t = T();
    const hits = [];
    // Pages
    ALL_NAV_TABS.filter(tab => tab !== "University").forEach(tab => {
      const lbl = tab === "Colleges" ? "All Colleges" : tab === "Departments" ? "All Departments" : (LABEL[tab] || tab);
      const grp = tab === "Colleges" ? "Colleges" : tab === "Departments" ? "Departments" : groupNameOf(tab);
      if (!qq || (lbl + " " + grp + " " + (PAGE_DESC[tab] || "")).toLowerCase().includes(qq)) {
        hits.push({cat: "Pages", title: lbl, sub: grp, tag: "Page", act: () => { close(); SHOW(tab); }});
      }
    });
    // Subjects
    const us = (t.uni_subj || {}).rows || [];
    us.forEach(r => {
      const code = r[0], nm = DATA.subjects[code] || (DATA.extra || {})[code] || (DATA.college_names || {})[code] || "";
      if (!qq || (code + " " + nm).toLowerCase().includes(qq)) {
        hits.push({cat: "Subjects", title: code + (nm ? " · " + nm : ""), sub: `${fmt(r[2])} registrations · ${r[1]} sections`, tag: "Subject",
          act: () => { close(); subjectModal(t, code, {sec: r[1], e: r[2], rs: r[6], ch: Math.round(r[4]), f: r[5]}, null); }});
      }
    });
    // Courses (only when searching to keep initial list snappy)
    if (qq.length >= 2) {
      const seen = new Set();
      Object.entries(t.uni_secs || {}).forEach(([sj, secs]) => secs.forEach(x => {
        const key = `${sj} ${x[0]}`;
        if (seen.has(key)) return;
        if ((key + " " + (x[1] || "")).toLowerCase().includes(qq)) {
          seen.add(key);
          const sr = us.find(r => r[0] === sj);
          hits.push({cat: "Courses", title: `${key} — ${x[1] || ""}`, sub: `Open ${sj} classes`, tag: "Course",
            act: () => { close(); subjectModal(t, sj, sr ? {sec: sr[1], e: sr[2], rs: sr[6], ch: Math.round(sr[4]), f: sr[5]} : null, null); }});
        }
      }));
      // Instructors
      const insMap = new Map();
      Object.entries(t.uni_secs || {}).forEach(([sj, secs]) => secs.forEach(x => {
        const n = (x[7] || "").trim();
        if (!n || FAC_TBA_RE.test(n) || !n.toLowerCase().includes(qq)) return;
        insMap.set(n, (insMap.get(n) || 0) + (x[5] || 0));
      }));
      [...insMap.entries()].sort((a, b) => b[1] - a[1]).slice(0, 8).forEach(([n, reg]) => {
        hits.push({cat: "Instructors", title: n, sub: `${fmt(reg)} registrations in ${t.name}`, tag: "Faculty",
          act: () => {
            close();
            const subjects = [...new Set([...Object.keys(t.uni_secs || {}), ...Object.keys(DATA.subjects), ...Object.keys(DATA.extra || {})])];
            const {rows, fl} = facultyOf(t, subjects);
            const f = fl.find(x => x.n === n);
            if (f) facultyModal(t, f, {total: sum(rows.map(r => r.e)), label: "the university's"});
          }});
      });
    }
    const maxPerCat = qq ? 10 : 6;
    const grouped = {};
    hits.forEach(x => { (grouped[x.cat] = grouped[x.cat] || []).push(x); });
    items = [];
    let html = "";
    Object.entries(grouped).forEach(([cat, arr]) => {
      const slice = arr.slice(0, maxPerCat);
      html += `<div class="cmdk-grp">${esc(cat)}</div>`;
      slice.forEach(it => {
        const idx = items.length;
        items.push(it);
        html += `<button type="button" class="cmdk-item" data-i="${idx}"><div><b>${esc(it.title)}</b><span>${esc(it.sub)}</span></div><span class="ck-tag">${esc(it.tag)}</span></button>`;
      });
    });
    if (!items.length) html = `<div style="padding:20px;text-align:center;color:var(--muted)">No matches for "${esc(q)}". Try a page name, subject code, course number, or instructor surname.</div>`;
    list.innerHTML = html;
    hi = 0;
    highlight();
    list.querySelectorAll(".cmdk-item").forEach(b => b.onclick = () => items[+b.dataset.i].act());
  };
  const highlight = () => {
    list.querySelectorAll(".cmdk-item").forEach((b, i) => {
      b.classList.toggle("hi", i === hi);
      if (i === hi) b.scrollIntoView({block: "nearest"});
    });
  };
  input.oninput = () => build(input.value);
  input.onkeydown = e => {
    if (e.key === "ArrowDown") { e.preventDefault(); hi = (hi + 1) % Math.max(items.length, 1); highlight(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); hi = (hi - 1 + Math.max(items.length, 1)) % Math.max(items.length, 1); highlight(); }
    else if (e.key === "Enter" && items[hi]) { e.preventDefault(); items[hi].act(); }
    else if (e.key === "Escape") { e.preventDefault(); close(); }
  };
  bg.onclick = e => { if (e.target === bg) close(); };
  document.getElementById("sbSearch").onclick = open;
  document.getElementById("topCmdk").onclick = open;
  document.addEventListener("keydown", e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); bg.hidden ? open() : close(); }
    else if (e.key === "/" && bg.hidden && !/INPUT|TEXTAREA|SELECT/.test((document.activeElement || {}).tagName || "")) { e.preventDefault(); open(); }
  });
}

window.addEventListener("hashchange", () => {
  const tab = ROUTE_TO_TAB[(window.location.hash || "").replace(/^#\/?/, "")];
  if (tab && SHOW && tab !== state.tab) SHOW(tab, true);
});
document.addEventListener("click", e => { const a = e.target.closest("a.lnk[data-go]"); if (a && SHOW) { e.preventDefault(); SHOW(a.dataset.go); } });
document.getElementById("sbBrand").onclick = () => { SHOW && SHOW("Home"); closeNav(); };
document.getElementById("menuBtn").onclick = openNav;
document.getElementById("sbClose").onclick = closeNav;
document.getElementById("sbBackdrop").onclick = closeNav;

const VALID_THEMES = ["liquid", "liquid-tinted", "glass", "charcoal", "random", "frost", "dark", "light"];
const curTheme = () => { const t = document.documentElement.dataset.theme; return VALID_THEMES.includes(t) ? t : "random"; };
function renderAll() { renderHeader(); renderTabs(); syncTheme(); }
function syncTheme() {
  const t = curTheme();
  document.querySelectorAll(".themesw button").forEach(b => { b.classList.toggle("on", b.dataset.t === t); b.setAttribute("aria-pressed", b.dataset.t === t ? "true" : "false"); });
  const ts = document.getElementById("themeSelect"); if (ts) ts.value = t;
}
function setTheme(t) {
  if (!VALID_THEMES.includes(t)) t = "random";
  if (curTheme() === t) return;
  const wasLight = isLight();
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("theme", t); } catch (e) {}
  syncTheme();
  // Only rebuild chart iframes when switching between light and dark-family themes (glass/charcoal/dark share transparent dark charts!)
  if (wasLight !== isLight()) {
    const y = window.scrollY;
    document.querySelector(".modal-bg")?.remove();
    renderAll();
    window.scrollTo({top: y, behavior: "instant"});
  }
}
document.addEventListener("click", e => {
  const b = e.target.closest(".themesw button"); if (b) setTheme(b.dataset.t);
});
document.addEventListener("change", e => {
  if (e.target && e.target.id === "themeSelect") setTheme(e.target.value);
});

function init() {
  if (!DATA.terms.length) { INSIGHT.textContent = "No enrollment collected yet."; return; }
  state.tab = "Home";
  const sel = document.getElementById("term");
  DATA.terms.forEach(t => sel.appendChild(h("option", {value: t.name}, esc(t.name + (t.name === DATA.newest ? " (newest)" : "")))));
  sel.value = state.term;
  sel.onchange = () => { state.term = sel.value; renderAll(); setTimeout(() => window.aiWarm && window.aiWarm(), 0); };

  const chips = SUBJROW.querySelector("#subjects");
  Object.entries(DATA.subjects).forEach(([code, name]) => {
    const c = h("button", {type: "button", class: "chip gold on", title: name, "data-code": code}, code);
    c.onclick = () => {
      const on = state.subjects.includes(code);
      if (on && state.subjects.length === 1) return;
      state.subjects = on ? state.subjects.filter(s => s !== code) : Object.keys(DATA.subjects).filter(s => s === code || state.subjects.includes(s));
      c.classList.toggle("on", !on); renderAll();
    };
    chips.appendChild(c);
  });
  SUBJROW.querySelector("#afiseReset").onclick = () => {
    state.subjects = Object.keys(DATA.subjects);
    chips.querySelectorAll(".chip").forEach(c => c.classList.add("on"));
    renderAll();
  };

  const cchips = COBROW.querySelector("#cobsubjects");
  COB_CODES.forEach(code => {
    const c = h("button", {type: "button", class: "chip gold on", title: progName(code), "data-code": code}, code);
    c.onclick = () => {
      const on = state.cob.includes(code);
      if (on && state.cob.length === 1) return;
      state.cob = on ? state.cob.filter(s => s !== code) : COB_CODES.filter(s => s === code || state.cob.includes(s));
      c.classList.toggle("on", !on); renderAll();
    };
    cchips.appendChild(c);
  });
  COBROW.querySelector("#cobReset").onclick = () => {
    state.cob = COB_CODES.slice();
    cchips.querySelectorAll(".chip").forEach(c => c.classList.add("on"));
    renderAll();
  };

  document.getElementById("footer").innerHTML = `Source: Bowie State University public class search (<a href="https://pcs.bowiestate.edu" target="_blank" rel="noopener">pcs.bowiestate.edu</a>), checked every hour with full summaries morning and night. A registration is one seat in one section, so a student enrolled in two courses counts twice. Page built ${fmtDay(DATA.generated)}.`;
  renderAll();
  initCmdK();
}
init();

// "● Latest enrollment checked …": the time of the last successful hourly check, read from GitHub
// (the page itself republishes only when enrollment changes). Green within two hours, gray otherwise.
(async function liveStatus() {
  const el = document.getElementById("live-status");
  if (!el) return;
  const show = (when, ok) => {
    const t = new Date(when).toLocaleString("en-US", {timeZone: "America/New_York", month: "short", day: "numeric", hour: "numeric", minute: "2-digit"});
    const nx = new Date(); nx.setSeconds(0, 0); if (nx.getMinutes() >= 50) nx.setHours(nx.getHours() + 1); nx.setMinutes(50);
    const nt = nx.toLocaleTimeString("en-US", {timeZone: "America/New_York", hour: "numeric", minute: "2-digit"});
    el.textContent = `Checked ${t} · next ~${nt} (hourly)`;
    el.className = "live " + (ok ? "on" : "off");
    el.title = ok ? "Checked within the last two hours" : "No successful check in the last two hours";
    const tl = document.getElementById("top-live");
    if (tl) {
      tl.hidden = false;
      tl.textContent = `Checked ${t}`;
      tl.className = "top-live " + (ok ? "on" : "off");
      tl.title = `Latest check ${t} · next about ${nt} (every hour)`;
    }
  };
  try {
    const r = await fetch("https://api.github.com/repos/krameshuno/bsu-enrollment-dashboard/actions/workflows/update_enrollment.yml/runs?per_page=1&status=success");
    const run = (await r.json()).workflow_runs?.[0];
    if (!run) throw new Error("no run");
    show(run.updated_at, Date.now() - new Date(run.updated_at) < 2 * 3600 * 1000);
  } catch (e) { show(DATA.generated_iso || Date.now(), false); }
  setTimeout(liveStatus, 5 * 60 * 1000);   // refresh the line every five minutes
})();
initChat();
function initChat() {
  const fab = DATA.chat_url ? "" : ` href="${DATA.app_url_chat}" target="_blank" rel="noopener"`;
  const ICON_CHAT = '<svg viewBox="0 0 24 24" width="21" height="21" aria-hidden="true"><path fill="currentColor" d="M12 3C6.5 3 2 6.8 2 11.5c0 2.4 1.2 4.6 3.1 6.1L4.3 21l3.9-1.9c1.2.4 2.5.6 3.8.6 5.5 0 10-3.8 10-8.5S17.5 3 12 3zm-4 9.7a1.2 1.2 0 110-2.4 1.2 1.2 0 010 2.4zm4 0a1.2 1.2 0 110-2.4 1.2 1.2 0 010 2.4zm4 0a1.2 1.2 0 110-2.4 1.2 1.2 0 010 2.4z"/></svg>';
  const ICON_X = '<svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true"><path fill="currentColor" d="M18.3 5.7L12 12l6.3 6.3-1.4 1.4L10.6 13.4 4.3 19.7 2.9 18.3 9.2 12 2.9 5.7l1.4-1.4 6.3 6.3 6.3-6.3z"/></svg>';
  const ICON_SEND = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="currentColor" d="M3.4 20.4l17.5-7.5c.8-.4.8-1.5 0-1.8L3.4 3.6c-.7-.3-1.4.3-1.3 1l1.3 6.3 9.1 1.1-9.1 1.1-1.3 6.3c-.1.7.6 1.3 1.3 1z"/></svg>';
  document.body.insertAdjacentHTML("beforeend", `<a class="ai-fab" id="aiFab" role="button" aria-label="Chat: ask a question about enrollment" title="Ask AI about enrollment"${fab}><span class="ai-fi">${ICON_CHAT}</span><span class="ai-fx">${ICON_X}</span></a>
<div class="ai-nudge" id="aiNudge" hidden><b>👋 Questions about enrollment?</b> Ask me here. <button id="aiNudgeX" aria-label="Dismiss">✕</button></div>
<div class="ai-pop" id="aiPop" hidden role="dialog" aria-label="Ask AI about enrollment">
  <div class="ai-head">
    <div class="ai-av" aria-hidden="true">${ICON_CHAT}</div>
    <div class="ai-ht"><b>Ask AI about enrollment</b><div class="ai-sub"><span class="ai-on"></span>Bowie State class enrollment only · answers from this page's data</div></div>
    <button id="aiBig" class="ai-hb" type="button" title="Bigger chat window" aria-label="Bigger chat window" aria-pressed="false">⤢</button>
    <button id="aiNew" class="ai-hb" title="Start a new chat" aria-label="Start a new chat">↻</button>
    <button id="aiX" class="ai-hb" title="Close (Esc)" aria-label="Close">${ICON_X}</button>
  </div>
  <nav class="ai-nav" id="aiNav" hidden aria-label="Jump to question"></nav>
  <div class="ai-log" id="aiLog"></div>
  <button type="button" class="ai-down" id="aiDown" hidden>↓ More below</button>
  <form class="ai-comp" id="aiForm"><textarea id="aiQ" rows="1" placeholder="Ask about enrollment…" aria-label="Your question"></textarea><button id="aiSend" title="Send" aria-label="Send">${ICON_SEND}</button></form>
  <div class="ai-foot"><label>Model <select id="aiModel"><option>checking which models work…</option></select></label><span class="ai-note">Gemma and GPT-OSS can take longer to answer, but they reason more carefully, which helps with comparisons and harder questions.</span><span>Free AI from the <a href="https://nationalresearchplatform.org/" target="_blank" rel="noopener">National Research Platform</a>. Answers can be wrong; check key numbers on the page.</span></div>
</div>`);
  if (!DATA.chat_url) return;
  const $ = id => document.getElementById(id), pop = $("aiPop"), log = $("aiLog"), q = $("aiQ");
  // Reading UX: anchor each new turn's question at the TOP of the viewport so long streaming answers
  // NEVER yank the reader past the opening line! Show "↓ More below" only if the answer overflows.
  const down = $("aiDown"), nav = $("aiNav");
  const hasMoreBelow = () => log.scrollHeight - log.scrollTop - log.clientHeight > 60;
  const syncDown = () => {
    if (hasMoreBelow()) { down.style.bottom = (pop.clientHeight - log.offsetTop - log.clientHeight + 10) + "px"; down.hidden = false; }
    else down.hidden = true;
  };
  log.addEventListener("scroll", syncDown, {passive: true});
  down.onclick = () => { log.scrollTo({top: log.scrollHeight, behavior: "smooth"}); down.hidden = true; };
  let turnCount = 0;
  function addJumpChip(turnEl, qText) {
    turnCount++;
    turnEl.id = "aiTurn" + turnCount;
    const short = qText.length > 26 ? qText.slice(0, 26).replace(/\s+\S*$/, "") + "…" : qText;
    const b = document.createElement("button");
    b.type = "button"; b.className = "ai-npill"; b.title = qText;
    b.innerHTML = `<b>Q${turnCount}</b> ${esc(short)}`;
    b.onclick = () => {
      nav.querySelectorAll(".ai-npill").forEach(x => x.classList.toggle("on", x === b));
      log.scrollTo({top: Math.max(0, turnEl.offsetTop - 10), behavior: "smooth"});
    };
    nav.appendChild(b);
    nav.querySelectorAll(".ai-npill").forEach(x => x.classList.toggle("on", x === b));
    nav.hidden = turnCount < 2;
    nav.scrollLeft = nav.scrollWidth;
  }
  function makeCollapsible(el) {
    el.querySelectorAll("h4").forEach(hd => {
      if (hd.dataset.colWired) return;
      hd.dataset.colWired = "1";
      hd.classList.add("ai-hcol");
      hd.title = "Click to collapse or expand this section";
      hd.onclick = () => {
        const shut = hd.classList.toggle("shut");
        let n = hd.nextElementSibling;
        while (n && n.tagName !== "H4" && !n.classList.contains("ai-meta")) {
          n.style.display = shut ? "none" : "";
          n = n.nextElementSibling;
        }
      };
    });
  }
  function followUps(question, answer) {
    const low = (question + " " + answer).toLowerCase();
    const out = [];
    if (/teach|instructor|faculty|professor|srinivasan/.test(low)) {
      out.push("Which of those sections are full or almost full?", "Compare online vs in-person counts", "What total credit hours is that?");
    } else if (/full|closed|wait/.test(low)) {
      out.push("Which subjects have the most open seats?", "Show the largest courses", "Compare with Fall 2026");
    } else if (/compare|fall|spring|winter|semester/.test(low)) {
      out.push("Which subjects grew the most?", "Which subjects dropped the most?", "Show the current fill rates");
    } else {
      out.push("Show this as a concise summary table", "Which sections are closed or nearly full?", "Compare with Fall 2026");
    }
    return out.slice(0, 3);
  }
  const setBig = () => { const b = pop.classList.contains("big"); $("aiBig").setAttribute("aria-pressed", b); $("aiBig").title = b ? "Smaller chat window" : "Bigger chat window"; };
  try { if (localStorage.getItem("aiBig") === "1") pop.classList.add("big"); } catch (e) {}
  setBig();
  $("aiBig").onclick = () => { pop.classList.toggle("big"); try { localStorage.setItem("aiBig", pop.classList.contains("big") ? "1" : "0"); } catch (e) {} setBig(); };
  const HINTS = ["Which classes are almost full?", "How is the College of Business doing?", "How many students take Nursing?",
    "What share of the university is AFISE?", "Who teaches COSC 112?"];
  let chat = [], busy = false, models = null;
  const PREF = ["qwen3-small", "gemma4-12b", "gpt-oss"];
  const NAMES = {"qwen3-small": "Qwen 3 (fastest, recommended)", "gemma4-12b": "Gemma 4 12B", "gpt-oss": "GPT-OSS"};
  function esc(t) { return String(t).replace(/[&<>]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;"}[c])); }
  function mdInline(s) {
    return s
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
      .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,;:!?]|$)/g, "$1<em>$2</em>");
  }
  function mdTable(lines) {
    const splitRow = l => l.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(c => c.trim());
    const isSep = l => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(l);
    const hasHdr = lines.length >= 2 && isSep(lines[1]);
    const rows = lines.filter((l, i) => !(hasHdr && i === 1) && !isSep(l)).map(splitRow);
    if (!rows.length) return "";
    const isNum = c => /^[+\-−$]?[\d,]+(?:\.\d+)?%?(?:\s*\/\s*[\d,]+)?$/.test(c.trim());
    const bodyRows = hasHdr ? rows.slice(1) : rows;
    const colCount = Math.max(...rows.map(r => r.length));
    const numCol = Array.from({length: colCount}, (_, ci) =>
      bodyRows.length > 0 && bodyRows.filter(r => r[ci] && isNum(r[ci])).length >= Math.ceil(bodyRows.length * 0.6)
    );
    let out = '<div class="ai-tbl-wrap"><table>';
    if (hasHdr) {
      out += "<thead><tr>" + rows[0].map((c, ci) => `<th${numCol[ci] ? ' class="n"' : ""}>${mdInline(c)}</th>`).join("") + "</tr></thead>";
    }
    out += "<tbody>" + bodyRows.map(r => "<tr>" + r.map((c, ci) => `<td${numCol[ci] ? ' class="n"' : ""}>${mdInline(c)}</td>`).join("") + "</tr>").join("") + "</tbody></table></div>";
    return out;
  }
  function md(t) {
    const blocks = [];
    let raw = esc(t).replace(/\r\n/g, "\n");
    // Protect fenced code blocks first
    raw = raw.replace(/```[^\n]*\n?([\s\S]*?)(?:```|$)/g, (_, code) => {
      const idx = blocks.length;
      blocks.push(`<pre>${code.replace(/\n$/, "")}</pre>`);
      return `\n@@BLK${idx}@@\n`;
    });
    const lines = raw.split("\n");
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i], trimmed = line.trim();
      if (!trimmed) { i++; continue; }
      const bm = /^@@BLK(\d+)@@$/.exec(trimmed);
      if (bm) { out.push(blocks[+bm[1]]); i++; continue; }
      // Markdown table
      if (/^\|.+\|\s*$/.test(trimmed)) {
        const tl = [];
        while (i < lines.length && /^\|.+\|\s*$/.test(lines[i].trim())) { tl.push(lines[i]); i++; }
        out.push(mdTable(tl)); continue;
      }
      // Heading
      const hm = /^(#{1,4})\s+(.+)$/.exec(trimmed);
      if (hm) { out.push(`<h4>${mdInline(hm[2])}</h4>`); i++; continue; }
      // Horizontal rule
      if (/^[-*_]{3,}$/.test(trimmed)) { out.push("<hr>"); i++; continue; }
      // Blockquote
      if (/^&gt;\s?/.test(trimmed)) {
        const bq = [];
        while (i < lines.length && /^&gt;\s?/.test(lines[i].trim())) { bq.push(lines[i].trim().replace(/^&gt;\s?/, "")); i++; }
        out.push(`<blockquote>${mdInline(bq.join(" "))}</blockquote>`); continue;
      }
      // Unordered list
      if (/^[-*•]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
          items.push(`<li>${mdInline(lines[i].trim().replace(/^[-*•]\s+/, ""))}</li>`); i++;
        }
        out.push(`<ul>${items.join("")}</ul>`); continue;
      }
      // Ordered list
      if (/^\d+\.\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
          items.push(`<li>${mdInline(lines[i].trim().replace(/^\d+\.\s+/, ""))}</li>`); i++;
        }
        out.push(`<ol>${items.join("")}</ol>`); continue;
      }
      // Paragraph (collect consecutive plain lines)
      const para = [];
      while (i < lines.length) {
        const l = lines[i].trim();
        if (!l || /^@@BLK\d+@@$/.test(l) || /^\|.+\|\s*$/.test(l) || /^#{1,4}\s+/.test(l) ||
            /^[-*•]\s+/.test(l) || /^\d+\.\s+/.test(l) || /^&gt;\s?/.test(l) || /^[-*_]{3,}$/.test(l)) break;
        para.push(mdInline(l)); i++;
      }
      if (para.length) out.push(`<p>${para.join("<br>")}</p>`);
    }
    return out.join("");
  }
  function addActions(el, rawText, elapsedTxt, turnEl, qText) {
    el.querySelector(".ai-meta")?.remove();
    el.querySelector(".ai-fu")?.remove();
    const bar = document.createElement("div"); bar.className = "ai-meta";
    const cp = document.createElement("button"); cp.type = "button"; cp.className = "ai-cp"; cp.textContent = "Copy";
    cp.onclick = () => {
      navigator.clipboard?.writeText(rawText).then(() => {
        cp.textContent = "✓ Copied"; setTimeout(() => { cp.textContent = "Copy"; }, 1600);
      }).catch(() => {});
    };
    const topBtn = document.createElement("button"); topBtn.type = "button"; topBtn.className = "ai-cp"; topBtn.textContent = "↑ Top";
    topBtn.title = "Scroll to the top of this answer";
    topBtn.onclick = () => { if (turnEl) log.scrollTo({top: Math.max(0, turnEl.offsetTop - 10), behavior: "smooth"}); };
    bar.append(cp, topBtn);
    if (elapsedTxt) { const sp = document.createElement("span"); sp.textContent = elapsedTxt; bar.appendChild(sp); }
    el.appendChild(bar);
    // Contextual follow-up pills to keep the conversation flowing in 1 click
    const fus = followUps(qText || "", rawText);
    if (fus.length) {
      const fu = document.createElement("div"); fu.className = "ai-fu";
      fu.innerHTML = `<span class="ai-hl">Follow up</span>` + fus.map(t => `<button type="button">${esc(t)}</button>`).join("");
      fu.querySelectorAll("button").forEach(b => b.onclick = () => ask(b.textContent));
      el.appendChild(fu);
    }
  }
  function bubble(role, text) {
    const d = document.createElement("div");
    d.className = "ai-msg " + (role === "user" ? "me" : "bot");
    if (role === "user") d.textContent = text;
    else d.innerHTML = md(text);
    log.appendChild(d); log.scrollTop = log.scrollHeight; down.hidden = true; return d;
  }
  function hints() {
    // Suggestions sit in the conversation under the greeting and scroll with it, so the greeting is never squeezed
    log.querySelectorAll(".ai-hints").forEach(e => e.remove());
    if (chat.length) return;
    const box = document.createElement("div"); box.className = "ai-hints";
    box.innerHTML = '<div class="ai-hl">Try asking</div><div class="ai-chips">' + HINTS.map(h => `<button type="button">${h}</button>`).join("") + "</div>";
    box.querySelectorAll("button").forEach(b => b.onclick = () => ask(b.textContent));
    log.appendChild(box);
  }
  function reset() {
    chat = []; turnCount = 0; log.innerHTML = "";
    nav.innerHTML = ""; nav.hidden = true; down.hidden = true;
    bubble("bot", `Hi! 👋 I answer questions about **class enrollment at Bowie State** (now showing **${state.term}**): any subject, AFISE, the College of Business, full classes, instructors, schedules or semester comparisons.\n\nType a question in everyday words, or tap one below.`);
    hints();
  }
  let modelsReady = null;   // one shared check, so a question asked early waits for it
  function loadModels() {
    if (!modelsReady) modelsReady = (async () => {
      try {
        models = await (await fetch(DATA.chat_url + "/models")).json();
        const best = PREF.find(m => models.includes(m)) || models[0];
        $("aiModel").innerHTML = models.map(m => `<option value="${m}"${m === best ? " selected" : ""}>${NAMES[m] || m} · NRP</option>`).join("");
      } catch (e) { $("aiModel").innerHTML = "<option>chat unavailable</option>"; models = null; modelsReady = null; }
    })();
    return modelsReady;
  }
  const ctxCache = {};
  async function one(slug) {
    if (!ctxCache[slug]) ctxCache[slug] = fetch(`ctx/${slug}.txt?v=${encodeURIComponent(DATA.generated)}`).then(r => r.text()).catch(() => "");
    return ctxCache[slug];
  }
  async function ctx() {
    // Every semester the page tracks, the selected one first, so questions can compare semesters.
    const cur = T(), others = DATA.terms.filter(t => t.slug !== cur.slug);
    // The semester on screen in full; the others as summaries, so the model is not swamped.
    const texts = await Promise.all([one(cur.slug), ...others.map(t => one(t.slug + "-summary"))]);
    return `The dashboard currently shows ${cur.name}; questions that name no semester are about it.\n\n` +
      texts.map((t, i) => `===== ${[cur, ...others][i].name} =====\n${t}`).join("\n\n");
  }
  // When a question names a subject (BIOL, nursing's NURS, ...) OR an instructor surname, add exact details
  const courseCache = {};
  function instructorDetail(text) {
    const cur = T();
    const tokens = (text || "").toLowerCase().match(/[a-z]{3,}/g) || [];
    const skip = new Set(["the","and","for","who","how","many","what","which","does","teach","teaches","teaching","class","classes","course","courses","section","sections","student","students","faculty","professor","instructor","instructors","spring","fall","winter","summer","this","that","with","from","about","show","list","tell","most","full","open","closed","online","person","total","seat","seats","share","enrollment","registrations","business","college","afise","university","bowie","state"]);
    const qWords = [...new Set(tokens.filter(w => !skip.has(w)))];
    if (!qWords.length) return "";
    const hits = [];
    const seen = new Set();
    // Hourly sections (detailed: status, room, format, instructor)
    (cur.sections || []).forEach(x => {
      const ins = (x.ins || "").trim();
      if (!ins) return;
      const low = ins.toLowerCase();
      if (qWords.some(w => low.includes(w))) {
        const k = `${x.c}-${x.sec}`;
        seen.add(k);
        hits.push(`${x.c}-${x.sec} (${x.t || ""}) | ${ins} | ${x.e || 0}/${x.cap || 0} | ${x.st || ""} | ${x.mod || ""} | ${x.m || "TBA"} | ${x.loc || ""}`);
      }
    });
    // University-wide sections for any other instructor
    Object.entries(cur.uni_secs || {}).forEach(([sj, list]) => list.forEach(x => {
      const ins = (x[7] || "").trim();
      if (!ins) return;
      const low = ins.toLowerCase();
      if (qWords.some(w => low.includes(w))) {
        const k = `${sj} ${x[0]}-${x[2]}`;
        if (seen.has(k)) return;
        hits.push(`${k} (${x[1] || ""}) | ${ins} | ${x[5] || 0}/${x[6] || 0} | ${x[3] || ""} | ${x[4] || "TBA"}`);
      }
    }));
    if (!hits.length) return "";
    return `\n\n===== Matching instructor sections in ${cur.name} (${hits.length} sections) =====\n` + hits.slice(0, 60).join("\n");
  }
  async function subjectDetail(text) {
    const cur = T();
    if (!courseCache[cur.slug]) courseCache[cur.slug] = fetch(`ctx/${cur.slug}-courses.json?v=${encodeURIComponent(DATA.generated)}`).then(r => r.json()).catch(() => ({}));
    const all = await courseCache[cur.slug];
    const said = text + " " + chat.slice(-4).map(m => m.content).join(" ");
    const words = new Set(said.toUpperCase().match(/[A-Z]{3,4}/g) || []);
    // Plain names too: "biology", "nursing", "computer science" ...
    const NAMES = {BIOL: /biolog/i, NURS: /nurs/i, COSC: /computer sci/i, ENGL: /english/i, PSYC: /psycholog/i, MATH: /\bmath/i,
      CHEM: /chemist/i, HIST: /histor/i, COMM: /communicat/i, MGMT: /management/i, MKTG: /marketing/i, CRJU: /criminal/i,
      SOCI: /sociolog/i, ACCT: /accounting/i, ECON: /econom/i, FINA: /financ/i, MUSC: /\bmusic/i, MUSA: /\bmusic/i, ART: /\bart\b/i,
      SOWK: /social work/i, EDUC: /educat/i, PHIL: /philosoph/i, PHYS: /physics/i, SPAN: /spanish/i, FREN: /french/i,
      INSS: /information sys/i, BUIS: /business info/i, DANL: /data anal/i, CTEC: /computer tech/i, HEED: /health ed/i,
      PHIS: /public health/i, PHIT: /health info/i, SPM: /sport/i, THEA: /theat/i, CAAS: /africa/i, FRSE: /freshman|first.year/i};
    Object.entries(NAMES).forEach(([c, re]) => { if (re.test(said)) words.add(c); });
    const hit = Object.keys(all).filter(code => words.has(code)).slice(0, 4);
    const subjTxt = hit.length ? "\n\n===== Course details for subjects named in the question =====\n" + hit.map(code => all[code]).join("\n") : "";
    return subjTxt + instructorDetail(said);
  }
  async function ask(text) {
    text = (text || "").trim();
    if (!text || busy) return;
    busy = true; $("aiSend").disabled = true; q.value = ""; q.style.height = "";
    chat.push({ role: "user", content: text }); hints();
    // Wrap question + answer in one turn anchored at the TOP of the viewport so reading starts from line 1!
    const turn = document.createElement("div"); turn.className = "ai-turn";
    const uEl = document.createElement("div"); uEl.className = "ai-msg me"; uEl.textContent = text;
    const out = document.createElement("div"); out.className = "ai-msg bot";
    out.innerHTML = '<span class="ai-dots"><i></i><i></i><i></i></span>';
    turn.append(uEl, out); log.appendChild(turn);
    addJumpChip(turn, text);
    // Scroll the question right to the top and KEEP IT THERE while streaming downward
    requestAnimationFrame(() => { log.scrollTo({top: Math.max(0, turn.offsetTop - 10), behavior: "smooth"}); syncDown(); });
    let answer = "", t0 = performance.now(), tFirst = 0;
    try {
      await loadModels();
      if (!models || !models.includes($("aiModel").value)) throw new Error("the model list could not be loaded");
      const sys = DATA.system + "\n\nDATA\n" + await ctx() + await subjectDetail(text);
      if (warming) await Promise.race([warming, new Promise(res => setTimeout(res, 6000))]);
      const r = await fetch(DATA.chat_url + "/chat", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model: $("aiModel").value, src, messages: [{ role: "system", content: sys }, ...chat.slice(-8)] }) });
      if (!r.ok) throw new Error("the model service answered " + r.status);
      let rafId = 0;
      const paint = () => {
        rafId = 0;
        out.innerHTML = md(answer) + '<span class="ai-cur" aria-hidden="true"></span>';
        syncDown();
      };
      const rd = r.body.getReader(), dec = new TextDecoder(); let buf = "";
      for (;;) {
        const { done, value } = await rd.read(); if (done) break;
        buf += dec.decode(value, { stream: true });
        const lines = buf.split("\n"); buf = lines.pop();
        for (const l of lines) {
          if (!l.startsWith("data:")) continue;
          const p = l.slice(5).trim(); if (p === "[DONE]") continue;
          try {
            const dl = JSON.parse(p).choices?.[0]?.delta?.content;
            if (dl) { if (!tFirst) tFirst = performance.now(); answer += dl; if (!rafId) rafId = requestAnimationFrame(paint); }
          } catch (e) {}
        }
      }
      if (rafId) cancelAnimationFrame(rafId);
      if (!answer) answer = "The model returned no answer. Try another model.";
    } catch (e) { answer = "Sorry, I couldn't reach the model (" + e.message + "). Try again or pick another model."; }
    out.innerHTML = md(answer);
    makeCollapsible(out);
    addActions(out, answer, tFirst ? `${((performance.now() - t0) / 1000).toFixed(1)}s · first word ${((tFirst - t0) / 1000).toFixed(1)}s` : "", turn, text);
    chat.push({ role: "assistant", content: answer });
    syncDown();
    busy = false; $("aiSend").disabled = false; q.focus();
  }
  // Where a chat started (question box, edge tab, a suggestion), counted by the relay with no personal data
  let src = "tab";
  const hit = from => { src = from; fetch(DATA.chat_url + "/hit", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ev: "open", src: from }) }).catch(() => {}); };
  // The first answer used to be slow: the page fetched the model list and this semester's data only when the first
  // question was sent, and the model then had to read all that data from scratch (later questions reuse it). So the
  // list and the data are fetched once the page is idle, and the model reads the data as soon as someone opens the
  // chat or points at its button, before the first question is typed.
  // The warm-up now runs as soon as the page has loaded (not only when someone points at the chat button), and the
  // relay answers it only once the model has read the data. A first question sent while it is still reading waits
  // for it (at most 6 seconds) instead of making the model read the same data twice at once.
  let warmed = "", warming = null;
  async function warm() {
    try {
      await loadModels();
      const m = $("aiModel").value, key = m + "|" + T().slug;
      if (!models || !models.includes(m) || warmed === key || busy) return;
      warmed = key;
      const sys = DATA.system + "\n\nDATA\n" + await ctx();
      const p = fetch(DATA.chat_url + "/chat", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ warm: true, model: m, src, messages: [{ role: "system", content: sys }, { role: "user", content: "Hello" }] }) })
        .catch(() => {}).finally(() => { if (warming === p) warming = null; });
      warming = p;
      setTimeout(() => { if (warmed === key) warmed = ""; }, 4 * 60 * 1000);   // warm again after a few quiet minutes
    } catch (e) {}
  }
  const prefetch = () => { loadModels(); ctx(); subjectDetail(""); warm(); };
  (window.requestIdleCallback || (f => setTimeout(f, 1500)))(prefetch, {timeout: 4000});
  ["mouseenter", "focus", "touchstart"].forEach(ev => $("aiFab").addEventListener(ev, warm, {passive: true}));
  $("aiModel").addEventListener("change", warm);
  window.aiWarm = warm;
  const open = v => { pop.hidden = !v; document.body.classList.toggle("ai-open", !!v); $("aiFab").setAttribute("aria-expanded", v ? "true" : "false");
    if (v) { $("aiNudge").hidden = true; loadModels(); warm(); if (!log.children.length) reset(); q.focus(); } };
  $("aiFab").onclick = e => { e.preventDefault(); if (pop.hidden) hit("tab"); open(pop.hidden); };
  // A small greeting above the launcher, once per visitor, a few seconds after the page opens
  // The greeting by the chat button shows on every visit (once per tab), so people know what the button is;
  // it goes away when the chat opens or when someone closes it.
  // Show the greeting on every page load, briefly, so people see what the chat button is for.
  setTimeout(() => { if (pop.hidden) { $("aiNudge").hidden = false; setTimeout(() => { $("aiNudge").hidden = true; }, 10000); } }, 1000);
  $("aiNudge").onclick = e => { if (e.target.id !== "aiNudgeX") { hit("tab"); open(true); } };
  // "Ask AI about this" buttons in the subject, instructor and department pop-ups
  window.askAI = t => { if (pop.hidden) hit("ctx"); else src = "ctx"; open(true); ask(t); };
  document.addEventListener("click", e => { const b = e.target.closest(".ask-ctx"); if (b) { e.preventDefault(); window.askAI(b.dataset.q); } });

  $("aiNudgeX").onclick = e => { e.stopPropagation(); $("aiNudge").hidden = true; };
  $("aiX").onclick = () => open(false);
  $("aiNew").onclick = reset;
  document.addEventListener("keydown", e => { if (e.key === "Escape") open(false); });
  $("aiForm").onsubmit = e => { e.preventDefault(); ask(q.value); };
  q.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(q.value); } });
  q.addEventListener("input", () => { q.style.height = ""; q.style.height = Math.min(Math.max(q.scrollHeight + 2, 40), 120) + "px";
    q.style.overflowY = q.scrollHeight > 120 ? "auto" : "hidden"; });
}
</script>
<style>
.ai-fab{position:fixed;right:20px;bottom:20px;z-index:1001;width:48px;height:48px;opacity:.95;border-radius:50%;background:var(--surface-2,rgba(32,32,35,0.88));backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px);border:1px solid var(--line-strong,rgba(255,255,255,0.22));color:var(--text,#f4f4f4);display:flex;align-items:center;justify-content:center;cursor:pointer;text-decoration:none;box-shadow:0 6px 18px rgba(0,0,0,.42),inset 0 1px 0 rgba(255,255,255,0.12);transition:transform .15s ease,border-color .15s ease,background .15s ease}
.ai-fab:hover{opacity:1;transform:scale(1.06);border-color:var(--blue,#648fff);background:var(--blue,#648fff);color:#fff}
body.ai-open .ai-fab{opacity:1}
.ai-fab:focus-visible{outline:3px solid var(--blue,#648fff);outline-offset:3px}
.ai-fx{display:none} body.ai-open .ai-fi{display:none} body.ai-open .ai-fx{display:flex}
.ai-fi,.ai-fx{align-items:center;justify-content:center} .ai-fi{display:flex}
.mh-r{display:flex;gap:10px;align-items:center}
.ai-nudge{position:fixed;right:20px;bottom:76px;z-index:1001;background:var(--modal-bg,rgba(22,22,24,0.92));backdrop-filter:blur(18px);color:var(--text,#f4f4f4);border:1px solid var(--line-strong,rgba(255,255,255,0.16));padding:8px 28px 8px 12px;border-radius:12px 12px 4px 12px;box-shadow:0 8px 24px rgba(0,0,0,.45);max-width:225px;font-size:12.5px;line-height:1.4;cursor:pointer;animation:ainu .3s ease}
.ai-nudge[hidden]{display:none}
.ai-nudge button{position:absolute;right:6px;top:6px;font-size:11px;border:0;background:none;color:var(--muted,#a3a3a3);cursor:pointer;padding:2px}
@keyframes ainu{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
.ai-foot{display:flex;flex-direction:column;gap:5px;font-size:12px;color:var(--muted);padding:8px 16px 12px;line-height:1.45;background:var(--topbar-bg);border-top:1px solid var(--line)}
.ai-foot a{color:var(--blue-text);font-weight:600}
.ai-foot label{display:flex;gap:8px;align-items:center;font-weight:600;color:var(--text)}
.ai-foot .ai-note{font-style:normal;font-size:11.5px;color:var(--muted)}
.ai-foot select{background:var(--surface);color:var(--text);border:1px solid var(--line-strong);border-radius:7px;padding:4px 8px;font-size:12px;font-weight:500;max-width:280px}
.ai-pop{position:fixed;right:20px;bottom:78px;z-index:1000;width:min(560px,calc(100vw - 32px));height:min(760px,calc(100vh - 130px));font-size:15px;display:flex;flex-direction:column;background:var(--modal-bg);backdrop-filter:var(--glass-blur);-webkit-backdrop-filter:var(--glass-blur);color:var(--text);border:1px solid var(--line-strong);border-radius:var(--radius);box-shadow:var(--shadow-lg),var(--glass-edge);overflow:hidden;animation:ainu .2s ease}
.ai-pop[hidden]{display:none}
.ai-head{display:flex;align-items:center;gap:11px;padding:13px 14px 13px 16px;background:var(--surface-2);border-bottom:1px solid var(--line);color:var(--text)}
.ai-av{width:34px;height:34px;border-radius:10px;background:var(--blue-soft,rgba(100,143,255,0.18));border:1px solid rgba(100,143,255,0.32);color:var(--blue-text,#8ab4ff);display:flex;align-items:center;justify-content:center;flex:none}
.ai-av svg{width:19px;height:19px}
.ai-ht{flex:1;min-width:0} .ai-ht b{font-size:15px;font-weight:700;letter-spacing:-0.01em;display:block}
.ai-sub{font-size:12px;color:var(--muted,#a8a8b0);margin-top:2px;display:flex;align-items:flex-start;gap:6px;line-height:1.35}
.ai-on{width:7px;height:7px;border-radius:50%;background:var(--green,#30d158);flex:none;margin-top:4px;box-shadow:0 0 0 3px rgba(48,209,88,0.22)}
.ai-hb{background:transparent;border:1px solid transparent;color:var(--muted,#b5b5ba);width:32px;height:32px;border-radius:8px;cursor:pointer;display:flex;align-items:center;justify-content:center;font-size:16px;padding:0;flex:none}
.ai-hb:hover{background:var(--surface-hover,rgba(255,255,255,0.10));border-color:var(--line,rgba(255,255,255,0.12));color:var(--text,#fff)} .ai-hb svg{width:16px;height:16px}
.ai-chips{display:flex;flex-wrap:wrap;gap:6px}
@media (max-width:700px){
  .ai-fab{right:14px;bottom:14px;width:44px;height:44px}
  body.ai-open .ai-fab{display:none}
  .ai-nudge{right:14px;bottom:66px}
  .ai-pop{right:0!important;left:0;bottom:0!important;width:auto!important;height:100vh!important;height:100dvh!important;border-radius:0;border:0}
}
.ai-nav{display:flex;align-items:center;gap:6px;overflow-x:auto;padding:7px 14px;background:var(--topbar-bg);border-bottom:1px solid var(--line);scrollbar-width:none;flex:none}
.ai-nav::-webkit-scrollbar{display:none}
.ai-nav[hidden]{display:none}
.ai-npill{flex:none;background:var(--surface);border:1px solid var(--line);color:var(--muted);border-radius:999px;padding:3px 10px;font-size:11.5px;white-space:nowrap;cursor:pointer;transition:all .14s ease}
.ai-npill b{color:var(--blue-text);margin-right:3px;font-weight:700}
.ai-npill:hover,.ai-npill.on{border-color:var(--blue);background:var(--blue-soft);color:var(--text)}
.ai-turn{display:flex;flex-direction:column;gap:8px;flex-shrink:0}
.ai-turn:last-child{min-height:calc(100% - 12px)}
.ai-hcol{cursor:pointer;user-select:none;display:flex;align-items:center;justify-content:space-between;gap:8px}
.ai-hcol::after{content:"▾";font-size:12px;color:var(--faint);transition:transform .15s ease}
.ai-hcol.shut::after{transform:rotate(-90deg)}
.ai-hcol:hover{color:var(--blue-text)}
.ai-fu{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-top:8px}
.ai-fu button{background:var(--surface-2);border:1px solid var(--line-strong);color:var(--text);border-radius:999px;padding:4px 10px;font-size:12px;font-weight:500;cursor:pointer;transition:all .14s ease}
.ai-fu button:hover{background:var(--blue);border-color:var(--blue);color:#fff}
.ai-log{flex:1 1 auto;min-height:0;overflow-y:auto;overflow-x:hidden;overscroll-behavior:contain;padding:16px 18px 18px;display:flex;flex-direction:column;gap:16px}
.ai-msg{max-width:92%;padding:12px 15px;border-radius:14px;line-height:1.62;font-size:14.5px;overflow-wrap:anywhere;flex-shrink:0;letter-spacing:0.004em}
.ai-pop.big{width:min(960px,calc(100vw - 48px));height:calc(100vh - 96px)}
.ai-log{scrollbar-width:thin;scrollbar-color:rgba(255,255,255,0.24) transparent}
.ai-log::-webkit-scrollbar{width:7px}.ai-log::-webkit-scrollbar-thumb{background:rgba(255,255,255,0.24);border-radius:4px}
.ai-down{position:absolute;left:50%;transform:translateX(-50%);z-index:2;background:var(--blue,#0a84ff);color:#fff;border:0;border-radius:999px;padding:6px 14px;font-size:12.5px;font-weight:600;cursor:pointer;box-shadow:0 4px 14px rgba(0,0,0,.45)}
.ai-down[hidden]{display:none}
@media (max-width:700px){.ai-pop.big{width:auto!important}#aiBig{display:none}}
.ai-msg.me{align-self:flex-end;max-width:84%;padding:9px 14px;background:var(--blue,#0a84ff);color:#fff;border-radius:16px 16px 4px 16px;white-space:pre-wrap;font-weight:500;box-shadow:0 2px 10px rgba(10,132,255,0.26)}
.ai-msg.bot{align-self:stretch;max-width:100%;padding:14px 16px 12px;background:var(--surface);border:1px solid var(--line);color:var(--text);border-radius:var(--radius-sm);box-shadow:var(--glass-edge)}
.ai-msg.bot > :first-child{margin-top:0}
.ai-msg.bot > :last-child{margin-bottom:0}
.ai-msg.bot p{margin:0 0 10px;max-width:68ch}
.ai-msg.bot h4{margin:14px 0 6px;font-size:14.5px;font-weight:750;letter-spacing:-0.01em;color:var(--text);padding-bottom:4px;border-bottom:1px solid var(--line)}
.ai-msg.bot ul,.ai-msg.bot ol{margin:0 0 10px;padding-left:20px;max-width:68ch}
.ai-msg.bot li{margin:4px 0;padding-left:2px}
.ai-msg.bot li::marker{color:var(--blue-text);font-weight:600}
.ai-msg.bot blockquote{margin:8px 0 10px;padding:8px 12px;border-left:3px solid var(--blue);background:var(--blue-soft);border-radius:0 8px 8px 0;color:var(--text)}
.ai-msg.bot hr{border:0;border-top:1px solid var(--line);margin:12px 0}
.ai-msg b{color:inherit;font-weight:700}
.ai-msg code{background:var(--surface-2);border:1px solid var(--line);padding:1px 5px;border-radius:5px;font-size:0.88em;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
.ai-tbl-wrap{overflow-x:auto;margin:10px 0 12px;border:1px solid var(--line-strong);border-radius:10px;background:var(--surface-2);scrollbar-width:thin}
.ai-msg table{border-collapse:collapse;margin:0;font-size:13px;width:100%;font-variant-numeric:tabular-nums}
.ai-msg th,.ai-msg td{padding:7px 10px;text-align:left;border-bottom:1px solid var(--line);white-space:nowrap}
.ai-msg th{background:var(--surface-hover);font-size:11.5px;font-weight:700;text-transform:uppercase;letter-spacing:0.04em;color:var(--muted);border-bottom:1px solid var(--line-strong)}
.ai-msg tbody tr:nth-child(even) td{background:rgba(127,127,127,0.04)}
.ai-msg tbody tr:hover td{background:var(--blue-soft)}
.ai-msg tbody tr:last-child td{border-bottom:0}
.ai-msg th.n,.ai-msg td.n{text-align:right}
.ai-msg pre{white-space:pre-wrap;background:var(--surface-2);border:1px solid var(--line-strong);padding:10px 12px;border-radius:10px;font-size:13px;line-height:1.5;margin:8px 0 10px}
.ai-cur{display:inline-block;width:7px;height:14px;background:var(--blue);border-radius:2px;margin-left:3px;vertical-align:-2px;animation:aicur .8s steps(2,start) infinite}
@keyframes aicur{to{opacity:0}}
.ai-meta{display:flex;align-items:center;gap:10px;margin-top:10px;padding-top:8px;border-top:1px solid var(--line);font-size:11.5px;color:var(--faint)}
.ai-cp{background:transparent;border:1px solid var(--line-strong);color:var(--muted);border-radius:6px;padding:2px 8px;font-size:11.5px;font-weight:600;cursor:pointer}
.ai-cp:hover{background:var(--surface-hover);color:var(--text);border-color:var(--blue)}
.ai-hints{display:flex;flex-direction:column;align-items:flex-start;gap:7px;margin-top:2px}
.ai-hl{font-size:11.5px;font-weight:700;text-transform:uppercase;letter-spacing:0.06em;color:var(--faint)}
.ai-hints button{text-align:left;background:var(--surface-2);color:var(--text);border:1px solid var(--line-strong);border-radius:999px;padding:6px 12px;cursor:pointer;font-size:13px;font-weight:500;transition:all .14s ease}
.ai-hints button:hover{background:var(--blue);color:#fff;border-color:var(--blue)}
.ai-comp{display:flex;gap:8px;align-items:flex-end;padding:10px 14px;border-top:1px solid var(--line);background:var(--topbar-bg)}
.ai-comp textarea:focus{outline:none;border-color:var(--blue);box-shadow:0 0 0 3px var(--blue-soft)}
.ai-comp textarea{flex:1;resize:none;background:var(--surface);color:var(--text);border:1px solid var(--line-strong);border-radius:12px;padding:10px 13px;font:inherit;font-size:14.5px;line-height:20px;height:42px;max-height:120px;overflow-y:hidden;scrollbar-width:none}
.ai-comp textarea::-webkit-scrollbar{display:none}
.ai-comp button{background:var(--blue,#0a84ff);color:#fff;border:0;border-radius:12px;width:42px;height:42px;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0;flex:none;transition:filter .14s ease}
.ai-comp button:hover{filter:brightness(1.1)}
.ai-comp button:disabled{opacity:.45}
.ai-dots i{display:inline-block;width:7px;height:7px;margin:0 2px;border-radius:50%;background:#a8a8a8;animation:aid 1s infinite}
.ai-dots i:nth-child(2){animation-delay:.15s}.ai-dots i:nth-child(3){animation-delay:.3s}
@keyframes aid{0%,80%,100%{opacity:.3}40%{opacity:1}}
</style>

<script src="https://sriramdashboards.web.app/health/badge.js" data-app="afise" defer></script>
</body></html>
"""


if __name__ == "__main__":
    print("Wrote", build())
