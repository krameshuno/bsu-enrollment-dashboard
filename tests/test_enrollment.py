"""Parsers, history files, and change detection (no network, no browser)."""

import json
import shutil
from datetime import date

import pandas as pd
import pytest

import config
import enrollment as en
import notify

ROW = """BUIS 260: Computer App In Business
Lecture (3.00 units) Open
Section 001 / Class Nbr 2143 / 15 Week Regular
Mon Wed Fri : 9:00 AM-9:50 AM
01/25/2027 - 05/10/2027
\t
H Haughton"""

AVAIL = """Processing Please wait
Class Information
Details
Availability
BUIS (Business Information Syst) 305: Fundamentals of Programming and Application Development for Business
Spring 2027
Enrollment Capacity
Class (Class Nbr)
\t
Description
\t
Status
\t
Enrolled/Limit


BUIS 305 (2146)
\t
Fund of Programming & App Dev
\t
Open
\t
5/25
"""


def test_parse_result_row():
    r = en.parse_result_row(ROW)
    assert r["course"] == "BUIS 260" and r["title"] == "Computer App In Business"
    assert r["component"] == "Lecture" and r["units"] == 3.0 and r["status"] == "Open"
    assert (r["section"], r["class_nbr"], r["session"]) == ("001", "2143", "15 Week Regular")
    assert r["meetings"] == "Mon Wed Fri : 9:00 AM-9:50 AM"
    assert (r["start"], r["end"]) == ("2027-01-25", "2027-05-10")
    assert r["instructor"] == "H Haughton"


def test_parse_wait_list_status_and_count():
    r = en.parse_result_row(ROW.replace(" Open", " Wait List"))
    assert r["status"] == "Wait List"
    assert en.parse_count("Search\n13 results\nBUIS 260") == 13


def test_parse_availability():
    a = en.parse_availability(AVAIL, "2146")
    assert (a["enrolled"], a["capacity"], a["status"]) == (5, 25, "Open")


def test_combined_section_picks_own_row():
    text = AVAIL.replace("BUIS 305 (2146)", "INSS 505 (3001)\nGrad\nOpen\n12/20\nBUIS 305 (2146)")
    assert en.parse_availability(text, "2146")["enrolled"] == 5
    assert en.parse_availability(text, "3001")["enrolled"] == 12


def test_terms():
    assert en.tracked("Spring 2027") and not en.tracked("Winter 2027")
    assert sorted(["Fall 2027", "Spring 2027", "Summer 2027", "Fall 2026"], key=en.term_key) == \
        ["Fall 2026", "Spring 2027", "Summer 2027", "Fall 2027"]
    terms = {"Fall 2026": {"available": True, "last_class_day": "2026-12-12"},
             "Spring 2027": {"available": True}, "Fall 2027": {"available": False}}
    assert en.default_term(terms) == "Spring 2027"
    assert en.should_collect("Fall 2026", terms, date(2026, 12, 20))
    assert not en.should_collect("Fall 2026", terms, date(2027, 1, 5))


def sec(nbr, course, enrolled, cap=25, status="Open", section="001"):
    subj, cat = course.split()
    return {"subject": subj, "catalog": cat, "course": course, "title": f"{course} title",
            "section": section, "class_nbr": nbr, "status": status, "enrolled": enrolled,
            "capacity": cap, "start": "2027-01-25", "end": "2027-05-10", "meetings": "MW",
            "instructor": "Staff"}


@pytest.fixture()
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "TERMS_DIR", tmp_path / "terms")
    monkeypatch.setattr(config, "TERMS_FILE", tmp_path / "terms.json")
    monkeypatch.setattr(config, "LAST_RUN_FILE", tmp_path / "last_run.json")
    monkeypatch.setattr(notify, "BEFORE_FILE", tmp_path / "before.json")
    return tmp_path


def test_history_and_changes(data):
    en.save_snapshot("Spring 2027", "2026-12-15",
                     [sec("1", "BUIS 260", 10), sec("2", "ACCT 211", 20), sec("3", "ECON 211", 5)])
    en.save_snapshot("Spring 2027", "2026-12-16",
                     [sec("1", "BUIS 260", 14), sec("2", "ACCT 211", 25, status="Closed"),
                      sec("4", "FINA 331", 3)])
    en.save_snapshot("Spring 2027", "2026-12-16",          # a second run the same day replaces it
                     [sec("1", "BUIS 260", 15), sec("2", "ACCT 211", 25, status="Closed"),
                      sec("4", "FINA 331", 3)])
    hist = en.load_history("Spring 2027")
    assert sorted(hist["date"].unique()) == ["2026-12-15", "2026-12-16"]
    before, after = en.snapshot(hist, "2026-12-15"), en.snapshot(hist)
    assert en.totals(after)["enrolled"] == 43
    ch = en.section_changes(before, after)
    moved = {r["class_nbr"]: r for r in ch["changed"]}
    assert set(moved) == {"1", "2"}
    assert moved["1"]["change"] == 5 and moved["2"]["change"] == 5
    assert moved["2"]["status"] == ("Open", "Closed")
    assert [r["class_nbr"] for r in ch["added"]] == ["4"]
    assert [r["class_nbr"] for r in ch["removed"]] == ["3"]
    cc = en.course_changes(before, after).set_index("course")
    assert cc.loc["BUIS 260", "change"] == 5 and cc.loc["FINA 331", "change"] == 3


def test_report(data):
    en.save_snapshot("Spring 2027", "2026-12-15", [sec("1", "BUIS 260", 10)])
    en.save_terms({"Spring 2027": {"available": True, "last_snapshot": "2026-12-15"}})
    notify.take_snapshot()
    en.save_snapshot("Spring 2027", "2026-12-16", [sec("1", "BUIS 260", 12), sec("9", "INSS 538", 7)])
    en.save_terms({"Spring 2027": {"available": True, "last_snapshot": "2026-12-16"},
                   "Summer 2027": {"available": True, "last_snapshot": None}})
    config.LAST_RUN_FILE.write_text(json.dumps({"date": "2026-12-16", "failed": []}))
    subject, body, n = notify.build_report(json.loads(notify.BEFORE_FILE.read_text()))
    assert n == 3                                          # one up, one new section, newest term posted
    assert "BUIS 260-001" in body and "10 -> 12 (+2)" in body
    assert "INSS 538-001" in body and "New semester posted: Summer 2027" in body
    assert "Total registrations: 19" in body and "Change since 2026-12-15: +9" in body


def test_morning_and_night_snapshots(data):
    en.save_snapshot("Spring 2027", "2026-12-16 06:50", [sec("1", "BUIS 260", 10)])
    en.save_terms({"Spring 2027": {"available": True, "last_snapshot": "2026-12-16 06:50"}})
    notify.take_snapshot()
    en.save_snapshot("Spring 2027", "2026-12-16 20:50", [sec("1", "BUIS 260", 13)])
    en.save_terms({"Spring 2027": {"available": True, "last_snapshot": "2026-12-16 20:50"}})
    config.LAST_RUN_FILE.write_text(json.dumps({"date": "2026-12-16 20:50", "failed": []}))
    hist = en.load_history("Spring 2027")
    assert len(hist) == 2                                  # the night run keeps the morning one
    assert list(en.daily_last(hist)["enrolled"]) == [13]
    assert en.day_on_or_before(hist, "2026-12-16") == "2026-12-16 20:50"
    subject, body, n = notify.build_report(json.loads(notify.BEFORE_FILE.read_text()))
    assert n == 1 and "10 -> 13 (+3)" in body


def test_duplicate_section_in_a_collection(data):
    before = pd.DataFrame([sec("1", "BUIS 260", 10), sec("1", "BUIS 260", 10)])
    after = pd.DataFrame([sec("1", "BUIS 260", 12)])
    ch = en.section_changes(before, after)
    assert len(ch["changed"]) == 1 and ch["changed"][0]["change"] == 2


def test_long_email_is_trimmed(monkeypatch):
    sent = {}

    class R:
        status_code, text = 200, "ok"

        def json(self):
            return {"err": None, "data": {"MessageId": "m1"}}
        request = type("Q", (), {"url": "x"})()

    monkeypatch.setenv("EMAIL_TO", "a@b.c")
    monkeypatch.setenv("EMAIL_API_URL", "https://mail.example")
    monkeypatch.setenv("EMAIL_SOURCE", "s@b.c")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(notify.requests, "get", lambda url, timeout, params: sent.update(params) or R())
    notify.send_email("s", "line\n" * 2000)
    assert len(sent["body"]) < notify.MAX_BODY + 200 and "Changes tab" in sent["body"]


def test_derived_measures(data):
    assert en.level("211") == "200s" and en.level("538") == "Graduate (500+)" and en.level("x") is None
    assert en.time_block("Mon Wed Fri : 9:00 AM-9:50 AM") == "Before 10 AM"
    assert en.time_block("Tue : 5:00 PM-7:30 PM") == "4–6 PM"
    assert en.time_block("Mon : 7:30 PM-10:00 PM") == "6 PM and later"
    assert en.time_block("To Be Announced") is None
    assert en.meeting_days("Tue Thu : 9:30 AM-10:45 AM") == ["Tue", "Thu"]
    snap = pd.DataFrame([dict(sec("1", "BUIS 260", 10), units=3.0), dict(sec("2", "ACCT 211", 25, 25, "Closed"), units=4.0)])
    assert en.credit_hours(snap).to_dict() == {"ACCT": 100.0, "BUIS": 30.0}
    for day, n in (("2026-12-14 06:50", 5), ("2026-12-14 20:50", 8), ("2026-12-15 06:50", 12)):
        en.save_snapshot("Spring 2027", day, [sec("1", "BUIS 260", n)])
    hist = en.load_history("Spring 2027")
    s = en.subject_series(hist)
    assert list(s.index) == ["2026-12-14", "2026-12-15"] and list(s["BUIS"]) == [8, 12]
    assert en.days_before_start("2026-12-15 06:50", "2027-01-25") == 41
    assert en.at_same_point(hist, "2027-01-25", 41)["BUIS"] == 12
    assert en.at_same_point(hist, "2027-01-25", 100) is None
    w = en.sections_to_watch(pd.DataFrame([dict(sec("1", "BUIS 260", 3), meetings="Mon : 9:00 AM-9:50 AM"),
                                            dict(sec("2", "ACCT 211", 25, 25, "Closed"))]))
    assert list(w["full"]["course"]) == ["ACCT 211"] and list(w["small"]["course"]) == ["BUIS 260"]


DETAILS = """Class Information
Details
Availability
BUIS (Business Information Syst) 260: Computer App In Business
Fall 2026
Lecture
Section 001 / Class Nbr 1585 Open
Days & Times
\t
Schedule
\t
Building/Room/Instructor
Tue Thu : 9:30 AM-10:45 AM
\t
8/24/2026 - 12/8/2026
\t
Business & Grad Studies-L3216
Instructor: Hamdan Alabsi
Final Exam Schedule
Section Dates
Class Begins08/24/2026
Last Date to Enroll09/04/2026
"""


def test_parse_details():
    d = en.parse_details(DETAILS)
    assert d["location"] == "Business & Grad Studies-L3216"
    assert (d["building"], d["room"]) == ("Business and Grad Studies", "L3216")
    assert d["last_day_to_enroll"] == "2026-09-04"
    assert en.parse_details(DETAILS.replace("Business & Grad Studies-L3216", "TBA"))["building"] == "Not assigned yet"
    assert en.parse_details(DETAILS.replace("Business & Grad Studies-L3216", "On-Line Course"))["building"] == "Online"
    assert en.parse_details("nothing")["location"] is None


def test_room_names_are_normalized():
    assert en.split_location("Business & Grad Studies-L2206") == ("Business and Grad Studies", "L2206")
    assert en.split_location("Business and Grad Studies-3209") == ("Business and Grad Studies", "3209")
    assert en.split_location("Martin Luther King Jr Ctr 3309") == ("Martin Luther King Jr Center", "3309")
    assert en.split_location("MLKC 3309") == ("Martin Luther King Jr Center", "3309")
    assert en.split_location("Off-Campus") == ("Off-Campus", "")
    assert en.split_location("On-Line Course; TBA")[0] == "Online"
    topic = DETAILS.replace("Business & Grad Studies-L3216", "click Section/see Topic header").replace(
        "Instructor: Hamdan Alabsi", "Instructor: Hamdan Alabsi\n\t\nMLKC 3309")
    d = en.parse_details(topic)
    assert (d["building"], d["room"]) == ("Martin Luther King Jr Center", "3309") and d["location"] == "MLKC 3309"


def test_phis_phit_kept_out_of_afise_and_faculty_view(data):
    en.save_snapshot("Spring 2027", "2026-12-15 06:50", [sec("1", "BUIS 260", 10)])
    en.save_snapshot("Spring 2027", "2026-12-16 06:50", [
        dict(sec("1", "BUIS 260", 12), instructor="S Srinivasan"), sec("2", "ACCT 211", 20),
        dict(sec("8", "PHIT 485", 15), instructor="S Srinivasan"), sec("9", "PHIS 301", 7)])
    en.save_terms({"Spring 2027": {"available": True, "last_snapshot": "2026-12-16 06:50"}})
    config.LAST_RUN_FILE.write_text(json.dumps({"date": "2026-12-16 06:50", "failed": []}))
    snap = en.snapshot(en.load_history("Spring 2027"))
    assert en.totals(en.afise(snap))["enrolled"] == 32 and en.totals(en.extra(snap))["enrolled"] == 22
    assert set(en.faculty(snap)["course"]) == {"BUIS 260", "PHIT 485"}
    lines, _ = notify.term_report("Spring 2027", "2026-12-15 06:50")
    body = "\n".join(lines)
    assert "Total registrations: 32 in 2 sections" in body                   # AFISE only
    assert "PHIS AND PHIT (separate" in body and "Total registrations: 22 in 2 sections" in body
    assert "SRIRAM SRINIVASAN'S CLASSES: 27 registrations across 2 listed sections" in body
