"""AFISE dashboard: Bowie State course enrollment (Streamlit).

Reads the daily snapshots in data/terms/ written by collect.py. The term menu holds every
semester on file, so past semesters stay one click away; the dashboard opens on the
newest semester whose classes are posted.
"""

from __future__ import annotations

import re

import pandas as pd
import streamlit as st

import importlib

import config
import d3charts as d3c
import enrollment as en

# Streamlit Cloud pulls new code without restarting Python, so a helper module imported
# before an update can be an old copy. Reload the project modules on each run so the
# page and its helpers always come from the same version.
config = importlib.reload(config)
en = importlib.reload(en)
d3c = importlib.reload(d3c)

st.set_page_config(page_title="AFISE dashboard", page_icon="🎓", layout="wide")


SUBJECT_COLORS = dict(zip(config.SUBJECTS, [d3c.BLUE, d3c.MAGENTA, d3c.GOLD, d3c.PURPLE, d3c.ORANGE]))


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
           "sections from Bowie State's public class search, collected every morning and night.")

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

hist = hist[hist["subject"].isin(subjects)]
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
c1.metric("Students enrolled", f"{t['enrolled']:,}",
          f"{signed(t['enrolled'] - tp['enrolled'])} since {short_day(prev_day)}" if tp else None,
          help="Seats taken across all sections. A student in two of these classes counts twice.")
c2.metric("Seats filled", pct(t["fill"]), f"{t['capacity']:,} seats in total", delta_color="off")
c3.metric("Sections", f"{t['sections']}",
          f"{t['open']} open, {t['closed']} closed, {t['waitlist']} wait list", delta_color="off")
c4.metric("Courses", f"{t['courses']}", f"{len(subj)} subjects", delta_color="off")


def insight() -> str:
    parts = []
    lead = subj["enrolled"].idxmax()
    shares = ", ".join(f"{s} has {int(r['enrolled']):,} students ({r['enrolled'] / max(t['enrolled'], 1):.0%} of seats)"
                       for s, r in subj.sort_values("enrolled", ascending=False).iterrows())
    parts.append(f"As of {fmt_day(as_of)}, {t['enrolled']:,} seats are taken in {term} across "
                 f"{t['sections']} sections, filling {pct(t['fill'])} of {t['capacity']:,} seats. "
                 f"By subject, {shares}. {lead} has the most students.")
    fullest = subj["fill"].idxmax() if subj["fill"].notna().any() else None
    if fullest:
        parts.append(f"{fullest} is the fullest subject at {pct(subj.loc[fullest, 'fill'])} of its seats.")
    top = courses.sort_values("enrolled", ascending=False).iloc[0]
    parts.append(f"The largest course is {top['course']} ({top['title']}) with {int(top['enrolled'])} students.")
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

tabs = st.tabs(["Overview", "Courses", "Trends", "Changes", "All sections", "Compare semesters"])

# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------
with tabs[0]:
    a, b = st.columns(2)
    with a:
        st.subheader("Students enrolled by subject")
        d3c.hbar_chart([f"{s}" for s in subj.index], subj["enrolled"], fmt=",.0f", signed=False,
                       colors=[SUBJECT_COLORS.get(s, d3c.BLUE) for s in subj.index], x_label="Students")
    with b:
        st.subheader("Share of seats filled by subject")
        d3c.hbar_chart(list(subj.index), subj["fill"] * 100, fmt=".0f", suffix="%", signed=False,
                       colors=[SUBJECT_COLORS.get(s, d3c.BLUE) for s in subj.index], x_label="Seats filled")

    st.subheader("When students are in class")
    st.caption("Students enrolled by subject and meeting day. Online classes with no meeting time are left out.")

    def meeting_days(text: str) -> list[str]:
        return [d for d in DAYS if re.search(rf"\b{d}\b", str(text))]

    grid = pd.DataFrame(0.0, index=subj.index, columns=DAYS)
    for r in snap.itertuples():
        for d in meeting_days(r.meetings):
            grid.loc[r.subject, d] += r.enrolled if pd.notna(r.enrolled) else 0
    grid = grid.loc[:, grid.sum() > 0]
    if grid.size:
        heat(list(grid.index), list(grid.columns), grid.values.tolist(), fmt=",.0f",
                    legend_label="Students", high_color=d3c.BLUE, show_values="all", extremes=False,
                    row_height=34)

    st.subheader("Sections by status")
    status = snap.pivot_table(index="subject", columns="status", values="class_nbr", aggfunc="count", fill_value=0)
    status = status.reindex(index=subj.index, columns=[c for c in ["Open", "Wait List", "Closed"] if c in status.columns])
    heat(list(status.index), list(status.columns), status.values.tolist(), fmt=".0f",
                legend_label="Sections", high_color=d3c.PURPLE, show_values="all", extremes=False, row_height=34)

# ---------------------------------------------------------------------------
# Courses
# ---------------------------------------------------------------------------
with tabs[1]:
    st.subheader("Seats filled in each course")
    st.caption("Each row is a course; the color shows the share of its seats taken, the label shows enrolled of limit.")
    cs = courses.sort_values(["subject", "course"])
    heat(
        list(cs["course"] + "  " + cs["title"].str.slice(0, 28)), ["Seats filled"],
        [[None if pd.isna(f) else f * 100] for f in cs["fill"]], fmt=".0f", suffix="%",
        text=[[f"{int(e)}/{int(c)}"] for e, c in zip(cs["enrolled"], cs["capacity"])],
        legend_label="Seats filled", high_color=d3c.BLUE, show_values="all", row_height=22, extremes=False)
    st.subheader("Largest courses")
    top = courses.sort_values("enrolled", ascending=False).head(15)
    d3c.hbar_chart(list(top["course"]), top["enrolled"], fmt=",.0f", signed=False,
                   colors=[SUBJECT_COLORS.get(s, d3c.BLUE) for s in top["subject"]], x_label="Students")

# ---------------------------------------------------------------------------
# Trends
# ---------------------------------------------------------------------------
with tabs[2]:
    upto = en.daily_last(hist[hist["date"] <= as_of])
    daily = upto.groupby(["date", "subject"])["enrolled"].sum().unstack(fill_value=0)
    if len(daily) < 2:
        st.info(f"Trends appear once there are two days of data (collection began {fmt_day(first_day)}).")
    else:
        st.subheader("Students enrolled over time")
        series = [{"label": "All subjects", "color": "#F4F4F4", "values": daily.sum(axis=1).tolist()}]
        series += [{"label": s, "color": SUBJECT_COLORS.get(s, d3c.BLUE), "values": daily[s].tolist()}
                   for s in daily.columns]
        d3c.line_chart(list(daily.index), series, fmt=",.0f", date_format="%b %-d", y_label="Students")
        st.subheader("Course enrollment day by day")
        st.caption("Each row is a course; darker cells mean more students. The last 30 collection days are shown.")
        cd = upto.groupby(["course", "date"])["enrolled"].sum().unstack().sort_index()
        cd = cd.iloc[:, -30:]
        heat(list(cd.index), [short_day(d) for d in cd.columns], cd.values.tolist(), fmt=",.0f",
                    legend_label="Students", high_color=d3c.BLUE, row_height=20, missing_label="Not listed")
        st.subheader("Daily change in students enrolled")
        d3c.bar_chart(list(daily.index), daily.sum(axis=1).diff().fillna(0).tolist(), fmt="+,.0f",
                      value_label="Change")

# ---------------------------------------------------------------------------
# Changes
# ---------------------------------------------------------------------------
with tabs[3]:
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
            d3c.hbar_chart(list(cc["course"]), cc["change"], fmt=",.0f", x_label="Change in students")
        else:
            st.write("No course changed.")

# ---------------------------------------------------------------------------
# All sections
# ---------------------------------------------------------------------------
with tabs[4]:
    table = snap.copy()
    table["Fill"] = table["enrolled"] / table["capacity"].where(table["capacity"] > 0)
    for label, base in (("Change (day)", prev if prev_day else None), ("Change (week)", week)):
        if base is not None and len(base):
            m = base.set_index("class_nbr")["enrolled"]
            table[label] = table["enrolled"] - table["class_nbr"].map(m)
    table = table.rename(columns={"course": "Course", "section": "Section", "class_nbr": "Class Nbr",
                                  "title": "Title", "status": "Status", "enrolled": "Enrolled",
                                  "capacity": "Limit", "meetings": "Meets", "instructor": "Instructor",
                                  "session": "Session"})
    cols = ["Course", "Section", "Class Nbr", "Title", "Status", "Enrolled", "Limit", "Fill"] + \
        [c for c in ("Change (day)", "Change (week)") if c in table] + ["Meets", "Instructor", "Session"]
    st.dataframe(table[cols], hide_index=True, width="stretch", height=560,
                 column_config={"Fill": st.column_config.ProgressColumn("Fill", format="percent", min_value=0, max_value=1)})
    st.download_button("Download these sections (CSV)", table[cols].to_csv(index=False),
                       file_name=f"{en.term_slug(term)}-{as_of}.csv", mime="text/csv")

# ---------------------------------------------------------------------------
# Compare semesters
# ---------------------------------------------------------------------------
with tabs[5]:
    st.subheader("Students enrolled by subject in each semester")
    st.caption("Each semester's latest collection day. A semester still registering will keep rising.")
    rows = {}
    for tm in sorted(with_data, key=en.term_key):
        h = load_history(tm)
        h = h[h["subject"].isin(subjects)]
        if len(h):
            rows[tm] = en.by_subject(en.snapshot(h))["enrolled"]
    comp = pd.DataFrame(rows).reindex(subjects).fillna(0)
    if comp.shape[1]:
        heat(list(comp.index), list(comp.columns), comp.values.tolist(), fmt=",.0f",
                    legend_label="Students", high_color=d3c.BLUE, show_values="all", extremes=False, row_height=34)
        d3c.hbar_chart(list(comp.columns), comp.sum().tolist(), fmt=",.0f", signed=False,
                       highlight=[term], x_label="Students, all selected subjects")

    finals = en.load_finals()
    finals = finals[finals["subject"].isin(subjects)] if len(finals) else finals
    st.subheader("Final enrollment of past semesters")
    if finals.empty:
        st.caption("Each semester's final numbers are recorded once, the morning after its last class "
                   "day. They will appear here and form the record for predicting future enrollment.")
    else:
        st.caption("Taken once, the morning after each semester's last class day.")
        fin = {tm: en.by_subject(finals[finals["term"] == tm])["enrolled"]
               for tm in sorted(finals["term"].unique(), key=en.term_key)}
        fdf = pd.DataFrame(fin).reindex(subjects).fillna(0)
        heat(list(fdf.index), list(fdf.columns), fdf.values.tolist(), fmt=",.0f",
             legend_label="Final students", high_color=d3c.PURPLE, show_values="all",
             extremes=False, row_height=34)

st.caption("Source: Bowie State University class search (pcs.bowiestate.edu), read once a day. "
           "Enrolled counts seats, so a student in two of these courses counts twice.")
