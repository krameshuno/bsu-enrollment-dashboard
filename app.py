"""AFISE dashboard: Bowie State course enrollment (Streamlit).

Reads the daily snapshots in data/terms/ written by collect.py. The term menu holds every
semester on file, so past semesters stay one click away; the dashboard opens on the
newest semester whose classes are posted.
"""

from __future__ import annotations

import re

import pandas as pd
import streamlit as st

import html as _html
import importlib
import json

import config
import d3charts as d3c
import enrollment as en
import assistant

# Streamlit Cloud pulls new code without restarting Python, so a helper module imported
# before an update can be an old copy. Reload the project modules on each run so the
# page and its helpers always come from the same version.
config = importlib.reload(config)
en = importlib.reload(en)
d3c = importlib.reload(d3c)
assistant = importlib.reload(assistant)

st.set_page_config(page_title="AFISE dashboard", page_icon="🎓", layout="wide")
# Hide the top toolbar (share, star, edit, and GitHub links) for a cleaner public page.
st.markdown("""<style>
[data-testid="stToolbar"], [data-testid="stToolbarActions"], [data-testid="stAppDeployButton"],
[data-testid="stDecoration"] {display: none !important;}
[data-testid="stHeader"] {background: transparent;}
</style>""", unsafe_allow_html=True)


SUBJECT_COLORS = dict(zip(config.SUBJECTS, [d3c.BLUE, d3c.MAGENTA, d3c.GOLD, d3c.PURPLE, d3c.ORANGE, "#009D9A"]))
SUBJECT_COLORS.update({"PHIS": d3c.GOLD, "PHIT": d3c.PURPLE})


def heat(*args, **kw):
    """Count heat maps: one-sided color scale from dark to the subject blue."""
    d3c.heatmap(*args, sequential=True, **kw)


DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


@st.cache_data(ttl=600)
def load_terms() -> dict:
    return en.load_terms()


@st.cache_data(ttl=600)
def load_history(term: str) -> pd.DataFrame:
    return en.load_history(term)


def fmt_day(d: str) -> str:
    """Snapshot label: 'Dec 16, 2026, 6:50 AM' (older day-only snapshots show the date)."""
    ts = pd.Timestamp(d)
    return ts.strftime("%b %-d, %Y, %-I:%M %p") if len(str(d)) > 10 else ts.strftime("%b %-d, %Y")


def short_day(d: str) -> str:
    ts = pd.Timestamp(d)
    return ts.strftime("%b %-d %-I%p").replace("AM", "am").replace("PM", "pm") if len(str(d)) > 10 else ts.strftime("%b %-d")


def signed(n) -> str:
    n = int(n)
    return f"+{n:,}" if n > 0 else f"{n:,}"


def pct(x) -> str:
    return "n/a" if x is None or pd.isna(x) else f"{x:.0%}"


# ---------------------------------------------------------------------------
# Term and filters
# ---------------------------------------------------------------------------
terms = load_terms()
with_data = sorted([t for t, i in terms.items() if i.get("last_snapshot")], key=en.term_key, reverse=True)

st.title("AFISE dashboard")
st.caption("Accounting, Business Information Systems, Economics, Finance, and Information Systems "
           "sections from Bowie State's public class search, checked every hour.")


@st.dialog("Classes", width="large")
def _subject_dialog(term, r):
    """One subject's classes and their enrollment, from the all-subjects collection."""
    secs = en.load_university_sections(term)
    secs = secs[secs["subject"] == r["subject"]]
    st.subheader(f"{r['subject']} classes · {term}")
    st.markdown(f"**{secs['catalog'].nunique()}** courses · **{int(r['sections'])}** sections · "
                f"**{int(r['enrolled']):,}** registrations ({r['reg_share']:.1f}% of the university) · "
                f"**{r['credit_hours']:,.0f}** credit hours · **{r['fill']:.0f}%** of seats filled")
    if secs.empty:
        st.info("The class list fills in after the next all-subjects collection.")
        return
    if "title" not in secs:
        secs = secs.assign(title=None)
    if "instructor" not in secs:
        secs = secs.assign(instructor=None)
    by = (secs.groupby("catalog", sort=False)
          .agg(title=("title", "first"),
               instructor=("instructor", lambda v: ", ".join(sorted({str(x) for x in v.dropna() if str(x).strip()}))),
               sections=("class_nbr", "nunique"), enrolled=("enrolled", "sum"),
               seats=("capacity", "sum")).reset_index())
    by["filled"] = (by["enrolled"] / by["seats"].where(by["seats"] > 0) * 100).round(0)
    by.insert(0, "course", r["subject"] + " " + by.pop("catalog").astype(str))
    st.dataframe(by.rename(columns={"course": "Course", "title": "Title", "instructor": "Instructor", "sections": "Sections",
                                    "enrolled": "Enrolled", "seats": "Seats", "filled": "Filled (%)"}),
                 hide_index=True, width="stretch")
    st.markdown("**Every section**")
    st.dataframe(secs.assign(course=r["subject"] + " " + secs["catalog"].astype(str))[
        ["course", "section", "instructor", "component", "meetings", "enrolled", "capacity"]].rename(
        columns={"course": "Course", "section": "Section", "instructor": "Instructor", "component": "Type", "meetings": "Meets",
                 "enrolled": "Enrolled", "capacity": "Seats"}), hide_index=True, width="stretch")
    if secs["title"].isna().all() or secs["instructor"].isna().all():
        st.caption("Course titles and instructors appear after the next all-subjects collection.")


@st.cache_data(ttl=300, show_spinner=False)
def _last_check():
    """Time of the last successful hourly check (GitHub Actions), cached five minutes."""
    import requests
    try:
        r = requests.get("https://api.github.com/repos/krameshuno/bsu-enrollment-dashboard/actions/workflows/"
                         "update_enrollment.yml/runs?per_page=1&status=success", timeout=8)
        return r.json()["workflow_runs"][0]["updated_at"]
    except Exception:
        return None


_lc = _last_check()
if _lc:
    _t = pd.Timestamp(_lc).tz_convert("America/New_York")
    _fresh = (pd.Timestamp.now(tz="UTC") - pd.Timestamp(_lc)) < pd.Timedelta(hours=2)
    _now = pd.Timestamp.now(tz="America/New_York")
    _next = (_now.floor("min").replace(minute=50) + (pd.Timedelta(hours=1) if _now.minute >= 50 else pd.Timedelta(0))).strftime("%-I:%M %p")
    st.markdown(f'<p style="margin:-8px 0 8px;color:#A8A8A8;font-size:0.85rem">'
                f'<span style="color:{"#24a148" if _fresh else "#6f6f6f"};margin-right:6px">●</span>'
                f'Latest enrollment checked {_t.strftime("%b %-d, %-I:%M %p")} · next check about {_next} (every hour) · Bowie State class search</p>',
                unsafe_allow_html=True)

if not with_data:
    st.info("No enrollment has been collected yet. The first collection runs every morning.")
    st.stop()

newest = en.default_term(terms) or with_data[0]
waiting = sorted([t for t, i in terms.items() if en.tracked(t) and not i.get("available")], key=en.term_key)

with st.sidebar:
    st.header("Semester")
    term = st.selectbox("Semester", with_data, index=with_data.index(newest) if newest in with_data else 0,
                        format_func=lambda t: f"{t} (newest)" if t == newest else t,
                        help="Every semester collected so far. The dashboard opens on the newest "
                             "semester with classes posted and moves on when the next one appears.")
    hist = load_history(term)
    days = sorted(hist["date"].unique(), reverse=True)
    as_of = st.selectbox("As of", days, format_func=fmt_day,
                         help="See enrollment as it stood at any collection (morning and night).")
    subjects = st.multiselect("Subjects", list(config.SUBJECTS), default=list(config.SUBJECTS),
                              format_func=lambda s: f"{s}, {config.SUBJECTS[s]}")
    if waiting:
        st.caption("Checked daily, classes not posted yet: " + ", ".join(waiting))
    info = terms.get(term, {})
    if info.get("first_class_day"):
        st.caption(f"Classes run {fmt_day(info['first_class_day'])} to {fmt_day(info['last_class_day'])}.")
    st.caption(f"Last collected {fmt_day(max(days))}.")

hist_all = hist                                   # every subject, PHIS and PHIT included
hist = hist[hist["subject"].isin(subjects)]        # AFISE subjects only: the basis of all AFISE totals
if hist.empty:
    st.warning("Pick at least one subject.")
    st.stop()
snap = en.snapshot(hist, as_of)
prev_day = en.previous_day(hist, as_of)
prev = en.snapshot(hist, prev_day) if prev_day else snap.iloc[0:0]
week_day = en.day_on_or_before(hist, (pd.Timestamp(as_of) - pd.Timedelta(days=7)).strftime("%Y-%m-%d"))
week = en.snapshot(hist, week_day) if week_day else None
first_day = hist["date"].min()

t = en.totals(snap)
tp = en.totals(prev) if prev_day else None
subj = en.by_subject(snap)
courses = en.by_course(snap)

# ---------------------------------------------------------------------------
# Headline numbers and insight
# ---------------------------------------------------------------------------
c1, c2, c3, c4 = st.columns(4)
c1.metric("Registrations", f"{t['enrolled']:,}",
          f"{signed(t['enrolled'] - tp['enrolled'])} since {short_day(prev_day)}" if tp else None,
          help="Seats taken across all sections. A student in two of these classes counts twice.")
c2.metric("Seats filled", pct(t["fill"]), f"{t['capacity']:,} seats in total", delta_color="off")
c3.metric("Sections", f"{t['sections']}",
          f"{t['open']} open, {t['closed']} closed, {t['waitlist']} wait list", delta_color="off")
c4.metric("Courses", f"{t['courses']}", f"{len(subj)} subjects", delta_color="off")


def insight() -> str:
    parts = []
    lead = subj["enrolled"].idxmax()
    shares = ", ".join(f"{s} has {int(r['enrolled']):,} registrations ({r['enrolled'] / max(t['enrolled'], 1):.0%} of seats)"
                       for s, r in subj.sort_values("enrolled", ascending=False).iterrows())
    parts.append(f"As of {fmt_day(as_of)}, {t['enrolled']:,} seats are taken in {term} across "
                 f"{t['sections']} sections, filling {pct(t['fill'])} of {t['capacity']:,} seats. "
                 f"By subject, {shares}. {lead} has the most registrations.")
    fullest = subj["fill"].idxmax() if subj["fill"].notna().any() else None
    if fullest:
        parts.append(f"{fullest} is the fullest subject at {pct(subj.loc[fullest, 'fill'])} of its seats.")
    top = courses.sort_values("enrolled", ascending=False).iloc[0]
    parts.append(f"The largest course is {top['course']} ({top['title']}) with {int(top['enrolled'])} registrations.")
    if week is not None and week_day != as_of:
        cc = en.course_changes(week, snap)
        gain = cc[cc["change"] > 0].head(3)
        tw = en.totals(week)
        parts.append(f"Since {short_day(week_day)}, enrollment changed by {signed(t['enrolled'] - tw['enrolled'])}"
                     + (": biggest gains in " + ", ".join(f"{r.course} ({signed(r.change)})" for r in gain.itertuples())
                        if len(gain) else "") + ".")
    full = snap[(snap["capacity"] > 0) & (snap["enrolled"] >= snap["capacity"])]
    if len(full):
        parts.append(f"{len(full)} section{'s are' if len(full) != 1 else ' is'} full.")
    return " ".join(parts)


st.info(insight())

tabs = st.tabs(["Overview", "Growth", "Courses", "Schedule", "University schedule", "University enrollment", "Subject group", "Rooms", "Changes",
                "All sections", "Compare semesters", "PHIS & PHIT", "AFISE Faculty", "Data health"])
upto = en.daily_last(hist[hist["date"] <= as_of])
n_days = upto["date"].nunique()

# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------
with tabs[0]:
    st.subheader("AFISE within the whole university")
    share = en.university_share(term, hist_all)
    if share.empty:
        st.caption("University-wide registrations are collected every hour; they will appear here "
                   "after the first collection for this semester.")
    else:
        uni = en.load_university(term)
        lastu = uni[uni["date"] == uni["date"].max()]
        r = share.iloc[-1]
        u1, u2, u3 = st.columns(3)
        u1.metric("University registrations", f"{r['university']:,.0f}",
                  help=f"{lastu['subject'].nunique()} subjects, {int(lastu['sections'].sum()):,} sections, {r['date']}")
        u2.metric("AFISE registrations", f"{r['afise']:,.0f}")
        u3.metric("AFISE share", f"{r['share'] * 100:.1f}%")
        d3c.hbar_chart(["AFISE", "Rest of the university"], [r["afise"], r["university"] - r["afise"]], fmt=",.0f",
                       signed=False, colors=[d3c.BLUE, "#6f6f6f"], x_label="Registrations", row_height=34)
        if pd.notna(r.get("uni_ch")):
            c1, c2, c3 = st.columns(3)
            c1.metric("University credit hours", f"{r['uni_ch']:,.0f}", help="Seats taken x course units, all subjects")
            c2.metric("AFISE credit hours", f"{r['afise_ch']:,.0f}")
            c3.metric("AFISE share of credit hours", f"{r['ch_share'] * 100:.1f}%")
            d3c.hbar_chart(["AFISE", "Rest of the university"], [r["afise_ch"], r["uni_ch"] - r["afise_ch"]],
                           fmt=",.0f", signed=False, colors=[d3c.BLUE, "#6f6f6f"], x_label="Student credit hours",
                           row_height=34)
        if len(share) >= 2:
            series = [{"label": "Share of registrations", "color": d3c.BLUE, "values": (share["share"] * 100).tolist()}]
            if share["ch_share"].notna().any():
                series.append({"label": "Share of credit hours", "color": d3c.MAGENTA,
                               "values": (share["ch_share"] * 100).tolist()})
            d3c.line_chart(share["date"].tolist(), series, y_label="AFISE share of the university", fmt=".1f",
                           suffix="%", height=260)
        st.caption("University registrations count every seat taken in every section in the class search, the "
                   "same measure as the AFISE numbers. They are collected separately and never added to AFISE "
                   "totals; PHIS and PHIT count toward the university, not AFISE.")

    a, b = st.columns(2)
    with a:
        st.subheader("Registrations by subject")
        d3c.hbar_chart([f"{s}" for s in subj.index], subj["enrolled"], fmt=",.0f", signed=False,
                       colors=[SUBJECT_COLORS.get(s, d3c.BLUE) for s in subj.index], x_label="Registrations")
    with b:
        st.subheader("Share of seats filled by subject")
        d3c.hbar_chart(list(subj.index), subj["fill"] * 100, fmt=".0f", suffix="%", signed=False,
                       colors=[SUBJECT_COLORS.get(s, d3c.BLUE) for s in subj.index], x_label="Seats filled")

    a, b = st.columns(2)
    with a:
        st.subheader("Student credit hours by subject")
        st.caption("Seats taken times course units: the workload measure departments are usually judged on.")
        sch = en.credit_hours(snap).reindex(subj.index).fillna(0)
        d3c.hbar_chart(list(sch.index), sch, fmt=",.0f", signed=False,
                       colors=[SUBJECT_COLORS.get(s, d3c.BLUE) for s in sch.index], x_label="Credit hours")
    with b:
        st.subheader("Sections by status")
        status = snap.pivot_table(index="subject", columns="status", values="class_nbr", aggfunc="count", fill_value=0)
        status = status.reindex(index=subj.index, columns=[c for c in ["Open", "Wait List", "Closed"] if c in status.columns])
        heat(list(status.index), list(status.columns), status.values.tolist(), fmt=".0f",
             legend_label="Sections", high_color=d3c.PURPLE, show_values="all", extremes=False, row_height=34)

# ---------------------------------------------------------------------------
# Growth: how enrollment is rising over time
# ---------------------------------------------------------------------------
with tabs[1]:
    if n_days < 2:
        st.info(f"Growth charts fill in from the second day of collection (collection of {term} "
                f"began {fmt_day(first_day)}). Each day adds a point, morning and night.")
    else:
        enr = en.subject_series(hist[hist["date"] <= as_of])
        start_day, end_day = enr.index[0], enr.index[-1]
        total_gain = enr.iloc[-1].sum() - enr.iloc[0].sum()
        gains = (enr.iloc[-1] - enr.iloc[0]).sort_values(ascending=False)
        st.markdown(f"**Since {short_day(start_day)}, seats taken in {term} changed by "
                    f"{signed(total_gain)}.** Fastest growing: {gains.index[0]} ({signed(gains.iloc[0])}); "
                    f"slowest: {gains.index[-1]} ({signed(gains.iloc[-1])}).")

        st.subheader("Registrations over time, by subject")
        series = [{"label": s, "color": SUBJECT_COLORS.get(s, d3c.BLUE), "values": enr[s].tolist(), "annotate": "latest"}
                  for s in enr.columns]
        d3c.line_chart(list(enr.index), series, fmt=",.0f", date_format="%b %-d", y_label="Registrations")

        st.subheader("Total registrations, all AFISE subjects")
        d3c.line_chart(list(enr.index), [{"label": "All subjects", "color": d3c.BLUE,
                                          "values": enr.sum(axis=1).tolist()}],
                       fmt=",.0f", date_format="%b %-d", y_label="Registrations")

        st.subheader("Registrations gained or lost each day")
        st.caption("Blue: registrations added that day. Orange: registrations dropped. Each row is a subject.")
        delta = enr.diff().iloc[1:]
        d3c.heatmap(list(delta.columns), [short_day(d) for d in delta.index], delta.T.values.tolist(),
                    fmt="+,.0f", signed=True, legend_label="Change", row_height=34)

        a, b = st.columns(2)
        with a:
            st.subheader("Share of seats filled, over time")
            fill = en.subject_series(hist[hist["date"] <= as_of], "fill") * 100
            d3c.line_chart(list(fill.index), [{"label": s, "color": SUBJECT_COLORS.get(s, d3c.BLUE),
                                               "values": fill[s].tolist(), "annotate": "latest"} for s in fill.columns],
                           fmt=".0f", suffix="%", date_format="%b %-d", y_label="Seats filled")
        with b:
            st.subheader("Each subject's share of all registrations")
            share = enr.div(enr.sum(axis=1), axis=0) * 100
            d3c.line_chart(list(share.index), [{"label": s, "color": SUBJECT_COLORS.get(s, d3c.BLUE),
                                                "values": share[s].tolist(), "annotate": "latest"} for s in share.columns],
                           fmt=".0f", suffix="%", date_format="%b %-d", y_label="Share of registrations")

        st.subheader("Open, wait-listed and closed sections over time")
        st_counts = upto.groupby(["date", "status"])["class_nbr"].count().unstack(fill_value=0)
        colors = {"Open": d3c.BLUE, "Wait List": d3c.GOLD, "Closed": d3c.ORANGE}
        d3c.line_chart(list(st_counts.index), [{"label": c, "color": colors.get(c, d3c.PURPLE),
                                                "values": st_counts[c].tolist(), "annotate": "latest"} for c in st_counts.columns],
                       fmt=".0f", date_format="%b %-d", y_label="Sections")

    if week is not None and week_day != as_of:
        st.subheader(f"Courses that gained or lost the most since {short_day(week_day)}")
        cc = en.course_changes(week, snap)
        cc = cc[cc["change"] != 0]
        movers = pd.concat([cc[cc["change"] > 0].head(10), cc[cc["change"] < 0].tail(8)])
        if len(movers):
            d3c.hbar_chart(list(movers["course"]), movers["change"], fmt=",.0f", x_label="Change in registrations")

    st.subheader("Compared with past semesters at the same point")
    first = info.get("first_class_day")
    dbs = en.days_before_start(as_of, first)
    rows = {}
    for other in with_data:
        if other == term:
            continue
        h = load_history(other)
        same = en.at_same_point(h[h["subject"].isin(subjects)], terms[other].get("first_class_day"), dbs) if dbs is not None else None
        if same is not None:
            rows[other] = same
    if rows and dbs is not None:
        st.caption(f"{term} is {dbs} days before its first class. Each bar compares today's seats with "
                   "that semester's seats the same number of days before its classes began.")
        for other, same in rows.items():
            diff = subj["enrolled"].sub(same.reindex(subj.index).fillna(0))
            st.markdown(f"**Against {other}:** {signed(diff.sum())} seats overall")
            d3c.hbar_chart(list(diff.index), diff, fmt=",.0f", x_label=f"Seats vs {other}")
    else:
        st.caption("This view compares this semester with earlier ones at the same number of days before "
                   "classes start. It fills in as more semesters are collected from registration onward; "
                   "the first full comparison will be Spring 2028 against Spring 2027.")

    curves = {}
    for other in with_data:
        f_day = terms[other].get("first_class_day")
        if not f_day:
            continue
        d = en.daily_last(load_history(other))
        d = d[d["subject"].isin(subjects)]
        tot = d.groupby("date")["enrolled"].sum()
        if len(tot) >= 2:
            curves[other] = {en.days_before_start(k, f_day): v for k, v in tot.items()}
    if len(curves) >= 2:
        st.subheader("Registration curves: seats taken by days before classes start")
        xs = sorted({x for c in curves.values() for x in c}, reverse=True)
        palette = [d3c.BLUE, d3c.MAGENTA, d3c.GOLD, d3c.PURPLE, d3c.ORANGE]
        d3c.line_chart([str(x) for x in xs],
                       [{"label": t, "color": palette[i % 5], "values": [c.get(x) for x in xs]}
                        for i, (t, c) in enumerate(curves.items())],
                       categories=True, fmt=",.0f", y_label="Registrations")

# ---------------------------------------------------------------------------
# Courses
# ---------------------------------------------------------------------------
with tabs[2]:
    st.subheader("Registrations by subject and course level")
    st.caption("Shows how the student pipeline moves from introductory to upper-level and graduate courses.")
    lv = snap.assign(level=snap["catalog"].map(en.level)).dropna(subset=["level"])
    lvl = lv.pivot_table(index="subject", columns="level", values="enrolled", aggfunc="sum", fill_value=0)
    lvl = lvl.reindex(index=subj.index, columns=[c for c in en.LEVELS if c in lvl.columns]).fillna(0)
    heat(list(lvl.index), list(lvl.columns), lvl.values.tolist(), fmt=",.0f",
         legend_label="Registrations", high_color=d3c.BLUE, show_values="all", extremes=False, row_height=34)

    grad = lv.assign(kind=lv["level"].map(lambda x: "Graduate" if x.startswith("Graduate") else "Undergraduate"))
    gk = grad.pivot_table(index="subject", columns="kind", values="enrolled", aggfunc="sum", fill_value=0)
    if "Graduate" in gk.columns:
        st.subheader("Graduate share of registrations by subject")
        gshare = (gk["Graduate"] / gk.sum(axis=1)).reindex(subj.index).fillna(0) * 100
        d3c.hbar_chart(list(gshare.index), gshare, fmt=".0f", suffix="%", signed=False,
                       colors=[SUBJECT_COLORS.get(s, d3c.BLUE) for s in gshare.index], x_label="Graduate registrations")

    st.subheader("Seats filled in each course")
    st.caption("Each row is a course; the color shows the share of its seats taken, the label shows enrolled of limit.")
    cs = courses.sort_values(["subject", "course"])
    heat(
        list(cs["course"] + "  " + cs["title"].str.slice(0, 28)), ["Seats filled"],
        [[None if pd.isna(f) else f * 100] for f in cs["fill"]], fmt=".0f", suffix="%",
        text=[[f"{int(e)}/{int(c)}"] for e, c in zip(cs["enrolled"], cs["capacity"])],
        legend_label="Seats filled", high_color=d3c.BLUE, show_values="all", row_height=22, extremes=False)

    st.subheader("Largest courses by registrations")
    top = courses.sort_values("enrolled", ascending=False).head(15)
    d3c.hbar_chart(list(top["course"]), top["enrolled"], fmt=",.0f", signed=False,
                   colors=[SUBJECT_COLORS.get(s, d3c.BLUE) for s in top["subject"]], x_label="Registrations")

    st.subheader("Class sizes")
    st.caption("How many sections have each number of registrations.")
    bins = pd.cut(snap["enrolled"].fillna(0), [-1, 9, 19, 29, 39, 10_000],
                  labels=["0–9", "10–19", "20–29", "30–39", "40+"])
    size = snap.assign(size=bins).pivot_table(index="subject", columns="size", values="class_nbr",
                                              aggfunc="count", fill_value=0, observed=False)
    size = size.reindex(index=subj.index).fillna(0)
    heat(list(size.index), [str(c) for c in size.columns], size.values.tolist(), fmt=".0f",
         legend_label="Sections", high_color=d3c.PURPLE, show_values="all", extremes=False, row_height=34)

    watch = en.sections_to_watch(snap)
    a, b = st.columns(2)
    fmt_cols = {"fill": st.column_config.ProgressColumn("Fill", format="percent", min_value=0, max_value=1)}
    with a:
        st.subheader("Full or wait-listed sections")
        st.caption("Demand may justify another section.")
        st.dataframe(watch["full"], hide_index=True, width="stretch", column_config=fmt_cols)
    with b:
        st.subheader("Small sections (under 8 registrations)")
        st.caption("Scheduled sections with few registrations so far; online sections are left out.")
        st.dataframe(watch["small"], hide_index=True, width="stretch", column_config=fmt_cols)

# ---------------------------------------------------------------------------
# Schedule
# ---------------------------------------------------------------------------
with tabs[3]:
    st.subheader("When classes meet")
    st.caption("Registrations by meeting day and start time. Online and to-be-announced sections are left out.")
    grid = pd.DataFrame(0.0, index=en.TIME_BLOCKS, columns=en.WEEKDAYS)
    for r in snap.itertuples():
        block = en.time_block(r.meetings)
        if block is None:
            continue
        for d in en.meeting_days(r.meetings):
            grid.loc[block, d] += r.enrolled if pd.notna(r.enrolled) else 0
    grid = grid.loc[:, grid.sum() > 0]
    if grid.size:
        heat(list(grid.index), list(grid.columns), grid.values.tolist(), fmt=",.0f",
             legend_label="Registrations", high_color=d3c.BLUE, show_values="all", extremes=False, row_height=34)

    st.subheader("When each subject has classes in session")
    st.caption("Sections meeting in each hour, by subject, with PHIS and PHIT shown for planning (they are not "
               "part of the AFISE totals). Each meeting day counts once, so a Mon/Wed/Fri class adds three across "
               "the week. Dark cells are the busiest hours: placing a new section away from them, and away from "
               "the hours other subjects your students take are busy, keeps overlap low.")
    sall = en.snapshot(hist_all, as_of) if as_of in set(hist_all["date"]) else en.snapshot(hist_all)
    plan_subjects = [s for s in list(subjects) + list(config.EXTRA_SUBJECTS) if s in set(sall["subject"])]
    sall = sall[sall["subject"].isin(plan_subjects)]
    days_present = [d for d in en.WEEKDAYS if any(d in en.meeting_days(m) for m in sall["meetings"])]
    day_pick = st.radio("Day", ["All weekdays"] + days_present, horizontal=True, key="sched_day")
    hg = en.hour_grid(sall, plan_subjects, None if day_pick == "All weekdays" else day_pick)
    hg = hg.loc[:, hg.sum() > 0]
    if hg.size:
        heat(list(hg.index), list(hg.columns), hg.values.tolist(), fmt=",.0f", legend_label="Sections in session",
             high_color=d3c.PURPLE, show_values="all", extremes=False, row_height=34)
        busy = (hg > 0).sum()
        st.caption("Subjects with classes in each hour: " + " · ".join(f"{h} {int(n)}" for h, n in busy.items()) +
                   ". Hours where many subjects meet at once are the ones most likely to clash for students "
                   "taking courses in more than one subject.")

    st.subheader("Busiest hours across the week")
    st.caption("All of these subjects together: sections in session by day and hour.")
    dg = en.hour_grid(sall, days_present, by="day")
    dg = dg.loc[:, dg.sum() > 0]
    if dg.size:
        heat(list(dg.index), list(dg.columns), dg.values.tolist(), fmt=",.0f", legend_label="Sections in session",
             high_color=d3c.PURPLE, show_values="all", extremes=False, row_height=34)

    st.subheader("Meeting days by subject")
    days_grid = pd.DataFrame(0.0, index=subj.index, columns=en.WEEKDAYS)
    for r in snap.itertuples():
        for d in en.meeting_days(r.meetings):
            days_grid.loc[r.subject, d] += r.enrolled if pd.notna(r.enrolled) else 0
    days_grid = days_grid.loc[:, days_grid.sum() > 0]
    heat(list(days_grid.index), list(days_grid.columns), days_grid.values.tolist(), fmt=",.0f",
         legend_label="Registrations", high_color=d3c.BLUE, show_values="all", extremes=False, row_height=34)

    st.subheader("Scheduled vs online or to be announced")
    mode = snap.assign(mode=snap["meetings"].map(lambda m: "Scheduled meetings" if en.is_scheduled(m)
                                                 else "Online or to be announced"))
    md = mode.pivot_table(index="subject", columns="mode", values="enrolled", aggfunc="sum", fill_value=0)
    md = md.reindex(index=subj.index).fillna(0)
    heat(list(md.index), list(md.columns), md.values.tolist(), fmt=",.0f",
         legend_label="Registrations", high_color=d3c.GOLD, show_values="all", extremes=False, row_height=34)

# ---------------------------------------------------------------------------
# University schedule: when every subject at Bowie State has classes in session (all subjects,
# collected with the university totals), with AFISE shown as one group
# ---------------------------------------------------------------------------
with tabs[4]:
    usec = en.load_university_sections(term)
    if usec.empty:
        st.info(f"University meeting times for {term} fill in after the next all-subjects collection "
                "(it runs every hour and takes a while to read every subject).")
    else:
        ug, uorder = en.university_groups(usec)
        timed = ug[ug["meetings"].map(lambda m: en.meeting_span(m) is not None)]
        n_all, n_timed = usec["class_nbr"].nunique(), timed["class_nbr"].nunique()
        n_af = timed[timed["group"] == en.UNI_AFISE]["class_nbr"].nunique()
        c1, c2, c3 = st.columns(3)
        c1.metric("University sections", f"{n_all:,}", f"{usec['subject'].nunique()} subjects", delta_color="off")
        c2.metric("With set meeting times", f"{n_timed:,}", f"{n_all - n_timed:,} online or to be announced",
                  delta_color="off")
        c3.metric("AFISE share of timed sections", f"{n_af / max(n_timed, 1) * 100:.1f}%", f"{n_af} AFISE sections",
                  delta_color="off")
        st.subheader("When each subject has classes in session")
        st.caption("Every subject at Bowie State. AFISE (ACCT, BUIS, DANL, ECON, FINA and INSS) is one row; the 15 "
                   "other subjects with the most timed sections have their own rows and the rest are grouped. Each "
                   "meeting day counts once, so a Mon/Wed/Fri class adds three across the week. This view is for "
                   "planning only; the Schedule tab keeps the AFISE detail.")
        udays = [d for d in en.WEEKDAYS if any(d in en.meeting_days(m) for m in timed["meetings"])]
        uday = st.radio("Day", ["All weekdays"] + udays, horizontal=True, key="uni_sched_day")
        ugrid = en.hour_grid(timed, uorder, None if uday == "All weekdays" else uday, by="group")
        ugrid = ugrid.loc[:, ugrid.sum() > 0]
        if ugrid.size:
            heat(list(ugrid.index), list(ugrid.columns), ugrid.values.tolist(), fmt=",.0f",
                 legend_label="Sections in session", high_color=d3c.PURPLE, show_values="all", extremes=False,
                 row_height=30)
        st.subheader("Busiest hours across the week")
        st.caption("The whole university: sections in session by day and hour.")
        udg = en.hour_grid(timed, udays, by="day")
        udg = udg.loc[:, udg.sum() > 0]
        if udg.size:
            heat(list(udg.index), list(udg.columns), udg.values.tolist(), fmt=",.0f",
                 legend_label="Sections in session", high_color=d3c.PURPLE, show_values="all", extremes=False,
                 row_height=34)
        st.subheader("AFISE's share of the classes in session, by hour")
        st.caption("Of all university sections meeting in each hour across the week, the percent that are AFISE. "
                   "Hours where AFISE's share is low but the university is busy are where AFISE students are most "
                   "likely to have classes in other subjects.")
        tot = en.hour_grid(timed.assign(group="all"), ["all"], by="group").iloc[0]
        af = en.hour_grid(timed, [en.UNI_AFISE], by="group").iloc[0]
        keep_h = [h for h in tot.index if tot[h] > 0]
        if keep_h:
            heat(["AFISE share (%)"], keep_h, [[round(af[h] / tot[h] * 100, 1) for h in keep_h]], fmt=",.1f",
                 legend_label="AFISE share of sections in session (%)", high_color=d3c.GOLD, show_values="all",
                 extremes=False, row_height=34)
            st.caption("University sections in session across the week: " +
                       " · ".join(f"{h} {int(tot[h])}" for h in keep_h) + ".")

# ---------------------------------------------------------------------------
# University enrollment: every other subject at Bowie State (AFISE, PHIS and PHIT left out)
# ---------------------------------------------------------------------------
with tabs[5]:
    uo = en.university_subjects(term, include_afise=True)
    uo = uo[~uo["afise"].astype(bool)].drop(columns=["afise"]).reset_index(drop=True)    # AFISE has its own tabs; PHIS/PHIT stay
    if uo.empty:
        st.info(f"University enrollment by subject for {term} fills in after the next all-subjects collection.")
    else:
        st.caption(f"Every subject at Bowie State except AFISE (ACCT, BUIS, DANL, ECON, FINA, INSS), PHIS and PHIT included, "
                   f"from the all-subjects collection on {uo['date'].iloc[0]}. Shares are of the whole university's "
                   "registrations and credit hours, AFISE included, so these subjects add up to less than 100%.")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Subjects", f"{len(uo)}")
        c2.metric("Registrations", f"{int(uo['enrolled'].sum()):,}", f"{uo['reg_share'].sum():.1f}% of the university",
                  delta_color="off")
        c3.metric("Credit hours", f"{uo['credit_hours'].sum():,.0f}", f"{uo['ch_share'].sum():.1f}% of the university",
                  delta_color="off")
        c4.metric("Seats filled", f"{uo['enrolled'].sum() / max(uo['capacity'].sum(), 1) * 100:.0f}%",
                  f"{int(uo['sections'].sum()):,} sections", delta_color="off")
        top5 = uo.nlargest(5, "enrolled")
        reg_total = max(uo["enrolled"].sum(), 1)
        half = int((uo.sort_values("enrolled", ascending=False)["enrolled"].cumsum() < reg_total / 2).sum()) + 1
        sized = uo[(uo["sections"] >= 5) & uo["fill"].notna()].sort_values("fill", ascending=False)
        msg = (f"**Largest:** " + ", ".join(f"{r.subject} ({int(r.enrolled):,})" for r in top5.itertuples())
               + f"; these five hold {top5['enrolled'].sum() / reg_total * 100:.0f}% of the registrations here, "
               f"and {half} of {len(uo)} subjects hold half.")
        if len(sized):
            msg += ("  \n**Fullest** (5+ sections): " + ", ".join(f"{r.subject} {r.fill * 100:.0f}%" for r in sized.head(3).itertuples())
                    + ". **Most empty seats:** " + ", ".join(f"{r.subject} {r.fill * 100:.0f}%" for r in sized.tail(3)[::-1].itertuples()) + ".")
        st.info(msg)
        st.subheader("Every subject at a glance")
        st.caption("Click a column header to sort. Bars compare each subject with the largest one; seats filled is out "
                   "of 100%.")
        view = uo.sort_values("enrolled", ascending=False).assign(fill=lambda d: d["fill"] * 100)
        st.caption("**Select a subject's row** to open its classes and their enrollment.")
        picked = st.dataframe(
            view[["subject", "sections", "enrolled", "reg_share", "credit_hours", "ch_share", "fill"]],
            hide_index=True, width="stretch", height=420,
            column_config={
                "subject": "Subject", "sections": "Sections",
                "enrolled": st.column_config.ProgressColumn("Registrations", format="%d", min_value=0,
                                                            max_value=int(view["enrolled"].max())),
                "reg_share": st.column_config.NumberColumn("Share of university registrations", format="%.1f%%"),
                "credit_hours": st.column_config.ProgressColumn("Credit hours", format="%.0f", min_value=0,
                                                                max_value=float(view["credit_hours"].max())),
                "ch_share": st.column_config.NumberColumn("Share of university credit hours", format="%.1f%%"),
                "fill": st.column_config.ProgressColumn("Seats filled", format="%.0f%%", min_value=0, max_value=100),
            }, on_select="rerun", selection_mode="single-row", key="uni_subject_pick")
        _rows = picked.selection.rows if picked is not None else []
        if _rows:
            _subject_dialog(term, view.iloc[_rows[0]])
        st.subheader("How the university's classes divide up, by subject")
        st.caption("Every subject in the table is a tile, sized by its share. Purple: PHIS and PHIT. Blue: every other "
                   "subject, darker when its seats are fuller. Hover a tile for its numbers.")
        size_by = st.radio("Size tiles by", ["Registrations", "Credit hours"], horizontal=True, key="uni_tm")
        ramp = ["#A6C8FF", "#78A9FF", "#4589FF", "#0F62FE", "#0043CE"]
        col = "enrolled" if size_by == "Registrations" else "credit_hours"
        share = "reg_share" if col == "enrolled" else "ch_share"
        d3c.treemap_chart([{
            "label": r.subject, "value": getattr(r, col),
            "color": "#8A3FFC" if r.subject in config.EXTRA_SUBJECTS else
            ("#6F6F6F" if pd.isna(r.fill) else ramp[min(4, int(max(0, r.fill * 100) // 20))]),
            "share": float(getattr(r, share)),
            "note": f"{int(r.sections)} sections · {'–' if pd.isna(r.fill) else f'{r.fill * 100:.0f}%'} of seats filled"}
            for r in uo.itertuples()],
            unit="registrations" if col == "enrolled" else "credit hours", share_of="the university")

# ---------------------------------------------------------------------------
# Subject group: any subjects offered this semester, added up, with their share of the university
# ---------------------------------------------------------------------------
with tabs[6]:
    ua = en.university_subjects(term, include_afise=True)
    if ua.empty:
        st.info(f"Subject groups for {term} fill in after the next all-subjects collection.")
    else:
        st.caption("Choose any subjects offered this semester to see what they add up to: registrations and credit "
                   f"hours together, and their share of the whole university (all-subjects collection on {ua['date'].iloc[0]}).")
        options = sorted(ua["subject"])
        default = [s for s in subjects if s in options]
        group = st.multiselect("Subjects in the group", options, default=default, key="subject_group")
        if not group:
            st.info("Choose one or more subjects.")
        else:
            g = ua[ua["subject"].isin(group)]
            tot_e, tot_c, tot_s = ua["enrolled"].sum(), ua["credit_hours"].sum(), ua["sections"].sum()
            ge, gc, gs, gcap = g["enrolled"].sum(), g["credit_hours"].sum(), g["sections"].sum(), g["capacity"].sum()
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Registrations", f"{int(ge):,}", f"{ge / tot_e * 100:.1f}% of the university", delta_color="off")
            c2.metric("Credit hours", f"{gc:,.0f}", f"{gc / tot_c * 100:.1f}% of the university", delta_color="off")
            c3.metric("Sections", f"{int(gs):,}", f"{gs / tot_s * 100:.1f}% of {int(tot_s):,}", delta_color="off")
            c4.metric("Seats filled", f"{ge / max(gcap, 1) * 100:.0f}%", f"{int(ge):,} of {int(gcap):,} seats", delta_color="off")
            a, b = st.columns(2)
            with a:
                st.subheader("Share of the university")
                d3c.hbar_chart(["Group: registrations", "Rest: registrations", "Group: credit hours", "Rest: credit hours"],
                               [ge / tot_e * 100, 100 - ge / tot_e * 100, gc / tot_c * 100, 100 - gc / tot_c * 100],
                               fmt=".1f", suffix="%", signed=False, x_label="Percent of the university", row_height=30,
                               colors=[d3c.GOLD, "#6f6f6f", d3c.MAGENTA, "#6f6f6f"])
            with b:
                st.subheader("What each subject brings")
                gg = g.sort_values("enrolled", ascending=False)
                d3c.hbar_chart([f"{r.subject} ({r.reg_share:.1f}%)" for r in gg.itertuples()], gg["enrolled"], fmt=",.0f",
                               signed=False, x_label="Registrations", row_height=22, colors=[d3c.GOLD] * len(gg))
            uh = en.load_university(term)
            if uh["date"].nunique() >= 2 and "credit_hours" in uh:
                days = uh.groupby("date")[["enrolled", "credit_hours"]].sum()
                mine = uh[uh["subject"].isin(group)].groupby("date")[["enrolled", "credit_hours"]].sum().reindex(days.index).fillna(0)
                st.subheader("The group's share over time")
                d3c.line_chart(list(days.index.astype(str)), [
                    {"label": "Share of registrations", "values": list(mine["enrolled"] / days["enrolled"] * 100), "color": d3c.GOLD},
                    {"label": "Share of credit hours", "values": list(mine["credit_hours"] / days["credit_hours"] * 100), "color": d3c.MAGENTA}],
                    y_label="Group share of the university", fmt=".1f", suffix="%")

# ---------------------------------------------------------------------------
# Rooms: which buildings and rooms are used, and when
# ---------------------------------------------------------------------------
with tabs[7]:
    if snap["building"].isna().all():
        st.info("Rooms are read from each class's details starting with the next collection "
                "(every morning and night). This view fills in then.")
    else:
        loc = snap.assign(building=snap["building"].fillna("Not read"),
                          room=snap["room"].fillna(""))
        short = {"Business and Grad Studies": "BGS", "Martin Luther King Jr Center": "MLK"}
        loc["room"] = [f"{short.get(b, b)} {r}" if r else "" for b, r in zip(loc["building"], loc["room"])]
        in_room = loc[loc["room"] != ""]
        online = int((loc["building"] == "Online").sum())
        tba = int((loc["building"] == "Not assigned yet").sum())
        st.caption("Room labels: BGS = Business and Grad Studies, MLK = Martin Luther King Jr Center.")
        st.markdown(f"**{len(in_room)} of {len(loc)} sections have a room;** {online} "
                    f"{'is' if online == 1 else 'are'} online and {tba} "
                    f"{'does' if tba == 1 else 'do'} not have a room assigned yet."
                    + (" Rooms for upcoming semesters are often assigned close to the start of classes."
                       if tba > len(loc) / 2 else ""))

        if True:
            st.subheader("Registrations by building")
            bld = loc.groupby("building")["enrolled"].sum().sort_values(ascending=False)
            bcol = [d3c.GOLD if x == "Online" else "#6F6F6F" if x in ("Not assigned yet", "Not read")
                    else d3c.BLUE for x in bld.index]
            d3c.hbar_chart(list(bld.index), bld, fmt=",.0f", signed=False, colors=bcol, x_label="Registrations")
        if True:
            st.subheader("Registrations by building and subject")
            bs = loc.pivot_table(index="building", columns="subject", values="enrolled", aggfunc="sum", fill_value=0)
            bs = bs.reindex(index=bld.index, columns=[s for s in subj.index if s in bs.columns]).fillna(0)
            heat(list(bs.index), list(bs.columns), bs.values.tolist(), fmt=",.0f",
                 legend_label="Registrations", high_color=d3c.BLUE, show_values="all", extremes=False, row_height=30)

        if len(in_room):
            def meetings_long(df: pd.DataFrame) -> pd.DataFrame:
                rows = []
                for r in df.itertuples():
                    block = en.time_block(r.meetings)
                    for d in en.meeting_days(r.meetings):
                        rows.append({"room": r.room, "building": r.building, "day": d, "block": block,
                                     "start": en.start_hour(r.meetings), "course": f"{r.course}-{r.section}",
                                     "enrolled": r.enrolled, "capacity": r.capacity})
                return pd.DataFrame(rows)

            ml = meetings_long(in_room)
            room_order = ml.groupby("room")["enrolled"].sum().sort_values(ascending=False).index.tolist()

            st.subheader("How busy each room is, by time of day")
            st.caption("Number of class meetings per week in each room and time block (a Mon-Wed-Fri class counts 3).")
            rt = ml.pivot_table(index="room", columns="block", values="course", aggfunc="count", fill_value=0)
            rt = rt.reindex(index=room_order, columns=[c for c in en.TIME_BLOCKS if c in rt.columns]).fillna(0)
            heat(list(rt.index), list(rt.columns), rt.values.tolist(), fmt=".0f",
                 legend_label="Meetings per week", high_color=d3c.PURPLE, show_values="all", extremes=False,
                 row_height=26)

            st.subheader("Registrations in each room, by day")
            rd = ml.pivot_table(index="room", columns="day", values="enrolled", aggfunc="sum", fill_value=0)
            rd = rd.reindex(index=room_order, columns=[d for d in en.WEEKDAYS if d in rd.columns]).fillna(0)
            heat(list(rd.index), list(rd.columns), rd.values.tolist(), fmt=",.0f",
                 legend_label="Registrations", high_color=d3c.BLUE, show_values="all", extremes=False, row_height=26)

            st.subheader("Seats filled in each room")
            rf = in_room.groupby("room")[["enrolled", "capacity"]].sum()
            rf["fill"] = rf["enrolled"] / rf["capacity"].where(rf["capacity"] > 0) * 100
            rf = rf.reindex(room_order)
            d3c.hbar_chart(list(rf.index), rf["fill"], fmt=".0f", suffix="%", signed=False, x_label="Seats filled")

            st.subheader("One room's week")
            pick = st.selectbox("Room", room_order, key="room_pick")
            one = ml[ml["room"] == pick]
            grid = pd.DataFrame("", index=en.TIME_BLOCKS, columns=en.WEEKDAYS)
            vals = pd.DataFrame(None, index=en.TIME_BLOCKS, columns=en.WEEKDAYS, dtype=float)
            for r in one.itertuples():
                if r.block is None:
                    continue
                grid.loc[r.block, r.day] = (grid.loc[r.block, r.day] + " " + r.course).strip()
                vals.loc[r.block, r.day] = (0 if pd.isna(vals.loc[r.block, r.day]) else vals.loc[r.block, r.day]) + (r.enrolled or 0)
            keep = [d for d in en.WEEKDAYS if grid[d].str.len().sum() > 0]
            if keep:
                heat(list(grid.index), keep, vals[keep].values.tolist(), fmt=",.0f", text=grid[keep].values.tolist(),
                     legend_label="Registrations", high_color=d3c.BLUE, show_values="all", extremes=False, row_height=34,
                     missing_label="Free")

            st.subheader("Room schedule")
            sched = in_room.assign(start=in_room["meetings"].map(en.start_hour)).sort_values(["room", "start"])
            st.dataframe(sched[["building", "room", "meetings", "course", "section", "title", "enrolled", "capacity"]]
                         .rename(columns=str.capitalize), hide_index=True, width="stretch")

# ---------------------------------------------------------------------------
# Changes
# ---------------------------------------------------------------------------
with tabs[8]:
    if not prev_day:
        st.info("Changes appear after the second collection.")
    else:
        st.subheader(f"What changed from {fmt_day(prev_day)} to {fmt_day(as_of)}")
        ch = en.section_changes(prev, snap)
        moved = pd.DataFrame(ch["changed"])
        if len(moved):
            moved["Status"] = moved["status"].map(lambda s: f"{s[0]} → {s[1]}" if s else "")
            show = moved.rename(columns={"course": "Course", "section": "Section", "title": "Title",
                                         "before": "Before", "after": "Now", "change": "Change",
                                         "capacity": "Limit"})
            st.dataframe(show[["Course", "Section", "Title", "Before", "Now", "Change", "Limit", "Status"]],
                         hide_index=True, width="stretch")
        else:
            st.write("No enrollment, limit, or status changes.")
        if ch["added"]:
            st.markdown("**New sections**")
            st.dataframe(pd.DataFrame(ch["added"])[["course", "section", "title", "meetings", "instructor", "enrolled", "capacity"]],
                         hide_index=True, width="stretch")
        if ch["removed"]:
            st.markdown("**Sections no longer listed**")
            st.dataframe(pd.DataFrame(ch["removed"])[["course", "section", "title", "enrolled", "capacity"]],
                         hide_index=True, width="stretch")
        st.subheader("Course gains and losses")
        cc = en.course_changes(prev, snap)
        cc = cc[cc["change"] != 0]
        if len(cc):
            d3c.hbar_chart(list(cc["course"]), cc["change"], fmt=",.0f", x_label="Change in registrations")
        else:
            st.write("No course changed.")

# ---------------------------------------------------------------------------
# All sections
# ---------------------------------------------------------------------------
with tabs[9]:
    table = snap.copy()
    table["Fill"] = table["enrolled"] / table["capacity"].where(table["capacity"] > 0)
    for label, base in (("Change (day)", prev if prev_day else None), ("Change (week)", week)):
        if base is not None and len(base):
            m = base.set_index("class_nbr")["enrolled"]
            table[label] = table["enrolled"] - table["class_nbr"].map(m)
    table = table.rename(columns={"course": "Course", "section": "Section", "class_nbr": "Class Nbr",
                                  "title": "Title", "status": "Status", "enrolled": "Enrolled",
                                  "capacity": "Limit", "meetings": "Meets", "instructor": "Instructor",
                                  "session": "Session", "location": "Room"})
    cols = ["Course", "Section", "Class Nbr", "Title", "Status", "Enrolled", "Limit", "Fill"] + \
        [c for c in ("Change (day)", "Change (week)") if c in table] + ["Meets", "Room", "Session"]
    st.dataframe(table[cols], hide_index=True, width="stretch", height=560,
                 column_config={"Fill": st.column_config.ProgressColumn("Fill", format="percent", min_value=0, max_value=1)})
    st.download_button("Download these sections (CSV)", table[cols].to_csv(index=False),
                       file_name=f"{en.term_slug(term)}-{as_of}.csv", mime="text/csv")

# ---------------------------------------------------------------------------
# Compare semesters
# ---------------------------------------------------------------------------
with tabs[10]:
    st.subheader("Registrations by subject in each semester")
    st.caption("A registration is one seat taken in one section, so a student taking three of these courses "
               "counts three times. The public class search does not show how many distinct students there "
               "are. Each semester's latest collection is shown; a semester still registering will keep rising.")
    st.caption("Winter and Summer are left out by default, since they are much smaller than Fall and "
               "Spring. Tick a box to include them.")
    cw, cs, _ = st.columns([1, 1, 4])
    incl_winter = cw.checkbox("Include Winter", value=False, key="cmp_winter")
    incl_summer = cs.checkbox("Include Summer", value=False, key="cmp_summer")

    def cmp_keep(tm: str) -> bool:
        season = (en.parse_term(tm) or ("", 0))[0]
        return (season != "Winter" or incl_winter) and (season != "Summer" or incl_summer)

    rows = {}
    for tm in sorted([t for t in with_data if cmp_keep(t)], key=en.term_key):
        h = load_history(tm)
        h = h[h["subject"].isin(subjects)]
        if len(h):
            rows[tm] = en.by_subject(en.snapshot(h))["enrolled"]
    comp = pd.DataFrame(rows).reindex(subjects).fillna(0)
    if comp.shape[1]:
        heat(list(comp.index), list(comp.columns), comp.values.tolist(), fmt=",.0f",
                    legend_label="Registrations", high_color=d3c.BLUE, show_values="all", extremes=False, row_height=34)
        st.subheader("Total registrations in each semester")
        d3c.hbar_chart(list(comp.columns), comp.sum().tolist(), fmt=",.0f", signed=False,
                       highlight=[term], x_label="Registrations, all selected subjects")

        cols = list(comp.columns)
        if len(cols) >= 2:
            st.subheader("Difference between two semesters")
            st.caption("Pick any two semesters. Each line joins the two registration counts for a subject; the "
                       "number on the right is the change from the first to the second (blue up, orange down). "
                       "A semester still registering is shown as it stands today.")
            ca, cb, _ = st.columns([1, 1, 2])
            sa = ca.selectbox("First semester", cols, index=len(cols) - 2, key="diff_a")
            sb = cb.selectbox("Second semester", cols, index=len(cols) - 1, key="diff_b")
            labs = ["Total"] + list(comp.index)
            d3c.dumbbell_chart(labs, [comp[sa].sum()] + comp[sa].tolist(), [comp[sb].sum()] + comp[sb].tolist(),
                               a_name=sa, b_name=sb)

    finals = en.load_finals()
    finals = finals[finals["subject"].isin(subjects) & finals["term"].map(cmp_keep)] if len(finals) else finals
    st.subheader("Final registrations of past semesters")
    if finals.empty:
        st.caption("Each semester's final numbers are recorded once, the morning after its last class "
                   "day. They will appear here and form the record for predicting future enrollment.")
    else:
        st.caption("Taken once, the morning after each semester's last class day.")
        fin = {tm: en.by_subject(finals[finals["term"] == tm])["enrolled"]
               for tm in sorted(finals["term"].unique(), key=en.term_key)}
        fdf = pd.DataFrame(fin).reindex(subjects).fillna(0)
        heat(list(fdf.index), list(fdf.columns), fdf.values.tolist(), fmt=",.0f",
             legend_label="Final registrations", high_color=d3c.PURPLE, show_values="all",
             extremes=False, row_height=34)

        if len(fin) >= 2:
            st.subheader("Final registrations by subject, semester to semester")
            st.caption("Compare like with like: Fall with Fall, Spring with Spring.")
            d3c.line_chart(list(fdf.columns), [{"label": s, "color": SUBJECT_COLORS.get(s, d3c.BLUE),
                                                "values": fdf.loc[s].tolist()} for s in fdf.index],
                           categories=True, fmt=",.0f", y_label="Final registrations")
            fch = {tm: en.credit_hours(finals[finals["term"] == tm]) for tm in fin}
            fcd = pd.DataFrame(fch).reindex(subjects).fillna(0)
            st.subheader("Final student credit hours by semester")
            heat(list(fcd.index), list(fcd.columns), fcd.values.tolist(), fmt=",.0f",
                 legend_label="Credit hours", high_color=d3c.GOLD, show_values="all", extremes=False, row_height=34)

# ---------------------------------------------------------------------------
# PHIS and PHIT: shown on their own, never added to the AFISE numbers
# ---------------------------------------------------------------------------
with tabs[11]:
    xall = en.extra(hist_all)
    xsnap = en.snapshot(xall, as_of) if len(xall) and as_of in set(xall["date"]) else (en.snapshot(xall) if len(xall) else xall)
    st.caption("Public Health Informatics (PHIS) and Public Health Informatics and Technology (PHIT). "
               "These are reported separately and are not included in any AFISE total on this dashboard.")
    if xsnap.empty:
        st.info(f"No PHIS or PHIT sections collected for {term} yet. They are read from the next collection on.")
    else:
        xt = en.totals(xsnap)
        c1, c2, c3 = st.columns(3)
        c1.metric("PHIS and PHIT registrations", f"{xt['enrolled']:,}")
        c2.metric("Seats filled", pct(xt["fill"]), f"{xt['capacity']:,} seats", delta_color="off")
        c3.metric("Sections", f"{xt['sections']}", f"{xt['open']} open, {xt['closed']} closed", delta_color="off")
        xs = en.by_subject(xsnap)
        st.markdown("**By subject:** " + ", ".join(f"{s} has {int(r['enrolled']):,} registrations in "
                                                  f"{int(r['sections'])} sections" for s, r in xs.iterrows()) + ".")
        a, b = st.columns(2)
        with a:
            st.subheader("Registrations by subject")
            d3c.hbar_chart(list(xs.index), xs["enrolled"], fmt=",.0f", signed=False,
                           colors=[d3c.GOLD, d3c.PURPLE][:len(xs)], x_label="Registrations")
        with b:
            st.subheader("Registrations by course")
            xc = en.by_course(xsnap).sort_values("enrolled", ascending=False)
            d3c.hbar_chart(list(xc["course"]), xc["enrolled"], fmt=",.0f", signed=False,
                           colors=[d3c.GOLD if s == "PHIS" else d3c.PURPLE for s in xc["subject"]], x_label="Registrations")
        xser = en.subject_series(xall[xall["date"] <= as_of])
        if len(xser) >= 2:
            st.subheader("PHIS and PHIT registrations over time")
            d3c.line_chart(list(xser.index), [{"label": s, "color": d3c.GOLD if s == "PHIS" else d3c.PURPLE,
                                               "values": xser[s].tolist(), "annotate": "latest"} for s in xser.columns],
                           fmt=",.0f", date_format="%b %-d", y_label="Registrations")
        st.subheader("PHIS and PHIT sections")
        _xt = xsnap.assign(instructor=xsnap["instructor"].where(~en.is_tba(xsnap["instructor"]), "TBA"))
        st.dataframe(_xt[["course", "section", "title", "instructor", "status", "enrolled", "capacity", "meetings",
                          "location"]].rename(columns=str.capitalize), hide_index=True, width="stretch")

# ---------------------------------------------------------------------------
# One faculty member's classes (all subjects, PHIS and PHIT included)
# ---------------------------------------------------------------------------
with tabs[12]:
    all_snap = en.snapshot(hist_all, as_of) if as_of in set(hist_all["date"]) else en.snapshot(hist_all)
    # Only the subjects picked above; PHIS and PHIT are included while every AFISE subject is picked.
    _keep = set(subjects) | (set(config.EXTRA_SUBJECTS) if set(config.SUBJECTS) <= set(subjects) else set())
    all_snap = all_snap[all_snap["subject"].isin(_keep)]
    names = en.faculty_names(all_snap) if len(all_snap) else []
    st.caption(f"Every instructor the class search lists for AFISE, PHIS and PHIT sections in {term}. "
               "Sections listed with no named instructor (\"Staff\", \"To Be Announced\" or blank) are grouped in the "
               "TBA card. Pick a card's name below to see the details.")
    per_row = 4
    for i in range(0, len(names), per_row):
        cols_f = st.columns(per_row)
        for col, nm in zip(cols_f, names[i:i + per_row]):
            ft = en.totals(en.by_instructor(all_snap, nm))
            with col.container(border=True):
                st.markdown(f"**{nm}**")
                st.markdown(f"{ft['enrolled']:,} registrations · {ft['sections']} section{'' if ft['sections'] == 1 else 's'} · {pct(ft['fill'])} filled")
                mc = en.modality_counts(en.by_instructor(all_snap, nm))
                st.caption(" · ".join(f"{v} {k.lower()}" for k, v in mc.items()))
    default_i = next((i for i, n in enumerate(names) if config.FACULTY_MATCH.lower() in n.lower()), 0)
    pick = st.selectbox("Faculty member", names, index=default_i if names else None, key="fac_pick")
    mall = en.by_instructor(hist_all[hist_all["subject"].isin(_keep)], pick) if pick else hist_all.iloc[0:0]
    msnap = en.by_instructor(all_snap, pick) if pick else all_snap.iloc[0:0]
    if msnap.empty:
        st.info(f"No sections listed for this instructor in {term}.")
    else:
        st.subheader(pick)
        mcp = en.modality_counts(msnap)
        st.markdown("**Sections by format:** " + (" · ".join(f"{v} {k.lower()}" for k, v in mcp.items()) or "none"))
        st.caption("Online means an online room or no set meeting times; in person means set meeting times "
                   "(the class search's instruction mode is used once it is read).")
        if pick == en.TBA:
            labels_tba = msnap["instructor"].fillna("").str.strip().replace("", "(blank)").value_counts()
            st.markdown(f"**{len(msnap)} sections** have no instructor assigned yet: " +
                        ", ".join(f"{k} ({v})" for k, v in labels_tba.items()) + ".")
        mt = en.totals(msnap)
        c1, c2, c3 = st.columns(3)
        c1.metric("Registrations", f"{mt['enrolled']:,}",
                  help="Seats taken across these sections. A student registered in two of them counts twice.")
        c2.metric("Seats still open", f"{max(mt['capacity'] - mt['enrolled'], 0):,}",
                  help="Seats left before these sections reach their limits.")
        c3.metric("Seats filled", pct(mt["fill"]), f"{mt['capacity']:,} seats", delta_color="off")
        lvl = msnap.assign(kind=msnap["catalog"].map(
            lambda c: "Graduate" if (en.level(c) or "").startswith("Graduate") else "Undergraduate"))
        by_kind = lvl.groupby("kind")["enrolled"].sum().reindex(["Undergraduate", "Graduate"]).fillna(0)
        total_k = max(by_kind.sum(), 1)
        st.subheader("Undergraduate and graduate registrations")
        st.markdown(" · ".join(f"**{k}:** {int(v):,} registrations ({v / total_k:.0%})" for k, v in by_kind.items()))
        a1, b1 = st.columns(2)
        with a1:
            d3c.hbar_chart(list(by_kind.index), by_kind.tolist(), fmt=",.0f", signed=False,
                           colors=[d3c.BLUE, d3c.PURPLE], x_label="Registrations")
        with b1:
            kd = lvl.pivot_table(index="subject", columns="kind", values="enrolled", aggfunc="sum", fill_value=0)
            kd = kd.reindex(columns=[c for c in ["Undergraduate", "Graduate"] if c in kd.columns])
            kd = kd.reindex([s for s in config.ALL_SUBJECTS if s in kd.index])
            heat(list(kd.index), list(kd.columns), kd.values.tolist(), fmt=",.0f", legend_label="Registrations",
                 high_color=d3c.BLUE, show_values="all", extremes=False, row_height=34)
        st.caption("Graduate means course numbers 500 and above. Rows are subjects (BUIS, INSS, PHIS, PHIT and "
                   "any other subject you teach).")

        st.subheader("Registrations in each class")
        ms = msnap.sort_values("enrolled", ascending=False)
        labels = [f"{r.course}-{r.section} ({int(r.enrolled or 0)}/{int(r.capacity or 0)})" for r in ms.itertuples()]
        d3c.hbar_chart(labels, ms["enrolled"].fillna(0).tolist(), fmt=",.0f", signed=False,
                       colors=[SUBJECT_COLORS.get(s, d3c.BLUE) for s in ms["subject"]], x_label="Registrations")
        st.caption("Each bar is one section, with registrations / seat limit. Cross-listed sections appear as "
                   "separate bars.")

        mser = mall[mall["date"] <= as_of]
        mdaily = en.daily_last(mser).groupby("date")["enrolled"].sum()
        if len(mdaily) >= 2:
            st.subheader("Registrations over time")
            d3c.line_chart(list(mdaily.index), [{"label": "Registrations", "color": d3c.BLUE, "values": mdaily.tolist()}],
                           fmt=",.0f", date_format="%b %-d", y_label="Registrations")

# ---------------------------------------------------------------------------
# Data health
# ---------------------------------------------------------------------------
with tabs[13]:
    st.subheader("Collection status")
    st.caption("Classes are read from Bowie State's class search every morning and night; a failed "
               "collection keeps the last good data and is retried two hours later.")
    rows = []
    for tm in sorted(terms, key=en.term_key, reverse=True):
        i = terms[tm]
        rows.append({"Semester": tm,
                     "Classes posted": "Yes" if i.get("available") else "Not yet",
                     "Last checked": i.get("last_checked", ""),
                     "Last collection": fmt_day(i["last_snapshot"]) if i.get("last_snapshot") else "",
                     "Sections": i.get("sections"),
                     "Final recorded": fmt_day(i["final_stamp"]) if i.get("final_stamp") else ""})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    last_run = json.loads(config.LAST_RUN_FILE.read_text()) if config.LAST_RUN_FILE.exists() else {}
    if last_run:
        failed = last_run.get("failed") or []
        msg = (f"Last run: {fmt_day(last_run['date'])} ({last_run.get('mode', 'daily')}), collected "
               f"{', '.join(last_run.get('collected', [])) or 'nothing new'}.")
        (st.warning if failed else st.success)(msg + (f" Failed: {', '.join(failed)}; a retry is scheduled." if failed else ""))
    missing = snap[snap["enrolled"].isna()]
    if len(missing):
        st.warning(f"{len(missing)} sections in this view have no enrollment reading.")
    st.caption(f"{len(with_data)} semesters on file, {hist['date'].nunique()} collections of {term}. "
               "Every collection is also stored in Firebase (Cloud Firestore).")

st.caption("Source: Bowie State University class search (pcs.bowiestate.edu), read once a day. "
           "A registration is one seat in one section, so a student in two of these courses counts twice.")


# ---------------------------------------------------------------------------
# Ask AI: a chat window docked at the bottom right of every page (like Google Chat or
# iMessage), answered by an NRP-hosted LLM
# ---------------------------------------------------------------------------
st.markdown("""<style>
/* launcher */
.st-key-ai_fab { position: fixed; right: 24px; bottom: 22px; z-index: 1000; width: auto !important; }
.st-key-ai_fab button[data-testid="stPopoverButton"], .st-key-ai_fab > div > div > button {
  border-radius: 999px; padding: 12px 20px; background: #0b57d0; color: #fff; border: 0;
  box-shadow: 0 6px 20px rgba(0,0,0,.45); font-weight: 600; font-size: 15px; }
/* the window */
div[data-baseweb="popover"]:has(.st-key-ai_head) { position: fixed !important; inset: auto 24px 84px auto !important;
  transform: none !important; z-index: 1001 !important; }
div[data-testid="stPopoverBody"]:has(.st-key-ai_head) { width: min(440px, 94vw) !important; max-width: 94vw !important;
  height: min(660px, calc(100vh - 108px)) !important; max-height: none !important; padding: 0 !important;
  border-radius: 18px !important; overflow: hidden !important; display: flex !important; flex-direction: column;
  background: #1b1d22; border: 1px solid #34373e; box-shadow: 0 16px 48px rgba(0,0,0,.55); }
/* one scroll only: the window is a fixed-height column and the conversation takes the space left */
[data-testid="stVerticalBlock"]:has(> [data-testid="stLayoutWrapper"] > .st-key-ai_log) { height: 100% !important;
  flex: 1 1 auto; min-height: 0; flex-wrap: nowrap !important; gap: 0 !important; }
[data-testid="stLayoutWrapper"]:has(> .st-key-ai_log) { flex: 1 1 auto !important; min-height: 0 !important;
  height: auto !important; }
.st-key-ai_log { height: 100% !important; overscroll-behavior: contain; }
.st-key-ai_log > * { flex-shrink: 0 !important; }
/* Streamlit pulls markdown up by 1rem to hide paragraph margins; we remove those margins, so undo it
   or the last line of every bubble is cut off */
.st-key-ai_log [data-testid="stMarkdownContainer"] { margin-bottom: 0 !important; }
.st-key-ai_log { overflow-x: hidden !important; }   /* never squeeze messages; scroll instead */
/* keep every character visible: wrap long words and numbers, let wide tables scroll sideways */
.st-key-ai_log [data-testid="stChatMessage"], .st-key-ai_log [data-testid="stChatMessageContent"] {
  overflow-wrap: anywhere; word-break: break-word; min-width: 0; }
.st-key-ai_log [data-testid="stChatMessageContent"] table { display: block; max-width: 100%; overflow-x: auto; }
.st-key-ai_log [data-testid="stChatMessageContent"] pre { white-space: pre-wrap; }
.st-key-ai_tools { position: relative; z-index: 2; background: #1b1d22; padding-bottom: 8px !important; }
[data-testid="stLayoutWrapper"]:has(> .st-key-ai_log) { margin-top: 2px; }
.st-key-ai_log { padding-top: 14px !important; padding-bottom: 14px !important; }
/* header */
.st-key-ai_head { background: #0b57d0; padding: 12px 16px; gap: 2px !important; }
.st-key-ai_head p { margin: 0; color: #fff; }
.ai-title { font-size: 16px; font-weight: 700; }
.ai-sub { font-size: 12px; opacity: .85; }
.st-key-ai_tools { padding: 8px 12px 0; }
.st-key-ai_tools [data-baseweb="select"] > div { min-height: 34px; border-radius: 999px; font-size: 13px; }
.st-key-ai_tools button { border-radius: 999px !important; min-height: 34px !important; font-size: 13px !important; }
/* conversation */
.st-key-ai_log { padding: 10px 12px !important; gap: 6px !important; scroll-behavior: smooth; }
.st-key-ai_log [data-testid="stChatMessage"] { width: fit-content; max-width: 84%; padding: 9px 14px !important;
  border-radius: 20px; margin: 2px 0; line-height: 1.45; font-size: 14.5px; background: transparent; }
.st-key-ai_log [data-testid="stChatMessage"] > div:first-child { display: none !important; }   /* no avatars */
.st-key-ai_log [data-testid="stChatMessage"] p { margin: 0 0 6px; }
.st-key-ai_log [data-testid="stChatMessage"] p:last-child { margin-bottom: 0; }
.st-key-ai_log [data-testid="stChatMessage"]:has(.u-msg) { margin-left: auto; background: #0b57d0;
  border-bottom-right-radius: 6px; }
.st-key-ai_log [data-testid="stChatMessage"]:has(.u-msg) * { color: #fff !important; }
.st-key-ai_log [data-testid="stChatMessage"]:not(:has(.u-msg)) { background: #2d3038; border-bottom-left-radius: 6px; }
.st-key-ai_log [data-testid="stChatMessage"] table { font-size: 12.5px; }
.u-msg { display: none; }
.ai-empty { text-align: center; color: #9aa0a6; padding: 34px 16px 10px; font-size: 13.5px; }
.ai-empty .big { font-size: 34px; display: block; margin-bottom: 6px; }
.ai-empty b { color: #e8eaed; font-size: 15px; }
/* suggestion chips */
.st-key-ai_hints { flex-direction: row !important; flex-wrap: wrap; gap: 6px !important; padding: 4px 12px 6px; }
.st-key-ai_hints > div { width: auto !important; flex: 0 0 auto !important; }
.st-key-ai_hints button { border-radius: 999px !important; font-size: 12.5px !important; padding: 2px 12px !important;
  min-height: 30px !important; background: #23324d !important; color: #c2d7ff !important; border: 1px solid #3b5584 !important; }
/* composer */
.st-key-ai_compose { padding: 6px 10px 10px; border-top: 1px solid #2d3038; }
.st-key-ai_compose [data-testid="stChatInput"] { border-radius: 999px !important; }
.st-key-ai_foot p { font-size: 11px; color: #80868b; text-align: center; margin: 0; padding: 0 0 8px; }
</style>""", unsafe_allow_html=True)
_token = ""
try:
    _token = (st.secrets.get("NRP_LLM_TOKEN", "") or "").strip()
except Exception:
    _token = ""
HINT_Q = {"Nursing registrations": "How many students are registered in Nursing?",
          "Almost-full classes": "Which classes are almost full?",
          "AFISE share": "What share of the university is AFISE?",
          "Who teaches COSC 112?": "Who teaches COSC 112?",
          "Most credit hours": "Which subjects have the most credit hours?"}
HINTS = list(HINT_Q)
NRP_MODELS = {"gemma4-12b": "Gemma 4 12B (recommended) · NRP", "qwen3-small": "Qwen 3 (fastest) · NRP",
              "gpt-oss": "GPT-OSS · NRP"}
with st.container(key="ai_fab"):
    with st.popover("💬 Ask AI"):
        with st.container(key="ai_head"):
            st.markdown(f'<p class="ai-title">Ask about AFISE or university enrollment</p><p class="ai-sub">{term} · data as of '
                        f'{fmt_day(as_of)} · Esc to close</p>', unsafe_allow_html=True)
        if not _token:
            st.info("The chat is not set up yet: add NRP_LLM_TOKEN to the app's secrets.")
        else:
            @st.cache_data(ttl=3600, show_spinner="Checking which NRP models are working…")
            def _models(tk: str) -> list[str]:
                return assistant.list_models(tk)
            try:
                models = [m for m in NRP_MODELS if m in set(_models(_token))]
            except Exception as exc:
                models = []
                st.error(f"Could not reach the NRP models ({type(exc).__name__}).")
            if models:
                st.session_state.setdefault("chat", [])
                pref = models[0]
                with st.container(key="ai_tools"):
                    c1, c2 = st.columns([3, 1.2], vertical_alignment="center", gap="small")
                    model = c1.selectbox("Model", models, index=models.index(pref), key="nrp_model",
                                         format_func=lambda m: NRP_MODELS.get(m, m),
                                         label_visibility="collapsed", help="NRP-hosted models running now")
                    if c2.button("✎ New chat", key="chat_clear", width="stretch"):
                        st.session_state["chat"] = []
                try:
                    log = st.container(height=290, key="ai_log", autoscroll=True)
                except TypeError:
                    log = st.container(height=290, key="ai_log")
                if not st.session_state["chat"]:
                    log.markdown('<div class="ai-empty"><span class="big">💬</span><b>Hi! Ask me anything about '
                                 f'university enrollment at Bowie State</b> (now showing {term}): any subject, the '
                                 'AFISE programs, full classes, instructors, schedules or comparisons with other '
                                 'semesters.<br>Just type a question in everyday words, or tap a suggestion below.'
                                 '<br><br><small>AI models hosted free by the National Research Platform (NRP). '
                                 'Answers can be wrong. Registrations count seats, not students.</small></div>', unsafe_allow_html=True)
                for m in st.session_state["chat"]:
                    log.chat_message(m["role"]).markdown(
                        ('<span class="u-msg"></span>' + _html.escape(m["content"])) if m["role"] == "user"
                        else m["content"], unsafe_allow_html=m["role"] == "user")
                pending = None
                if not st.session_state["chat"]:
                    with st.container(key="ai_hints", horizontal=True):
                        for i, h in enumerate(HINTS):
                            if st.button(h, key=f"hint_{i}"):
                                pending = HINT_Q[h]
                with st.container(key="ai_compose"):
                    q = st.chat_input("Message", key="chat_q") or pending
                if q:
                    st.session_state["chat"].append({"role": "user", "content": q})
                    log.chat_message("user").markdown('<span class="u-msg"></span>' + _html.escape(q),
                                                      unsafe_allow_html=True)
                    snap_ctx = en.snapshot(hist_all, as_of) if as_of in set(hist_all["date"]) else en.snapshot(hist_all)
                    ctx = f"The dashboard currently shows {term}; questions that name no semester are about it.\n\n" + \
                        f"===== {term} =====\n" + assistant.context(term, fmt_day(as_of), snap_ctx, hist_all, terms)
                    for _t in sorted(terms, key=en.term_key, reverse=True):
                        if _t == term or not terms[_t].get("last_snapshot"):
                            continue
                        try:
                            _h = en.load_history(_t)
                            if len(_h):
                                ctx += f"\n\n===== {_t} (summary) =====\n" + assistant.context(
                                    _t, fmt_day(_h["date"].max()), en.snapshot(_h), _h, terms, full=False)
                        except Exception:
                            pass
                    msgs = [{"role": "system", "content": assistant.SYSTEM + "\n\nDATA\n" + ctx}] + \
                           st.session_state["chat"][-10:]
                    with log.chat_message("assistant"):
                        try:
                            answer = st.write_stream(assistant.stream_chat(_token, model, msgs))
                        except Exception as exc:
                            answer = f"The model did not answer ({type(exc).__name__}). Try again or pick another model."
                            st.error(answer)
                    st.session_state["chat"].append({"role": "assistant", "content": str(answer)})
