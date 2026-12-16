"""Firebase storage, failed-job retries, and final collections, with an in-memory Firestore."""

import json
import uuid
from datetime import date

import pytest

import check_jobs
import collect
import config
import enrollment as en
import notify
import store
from tests.test_enrollment import data, sec  # noqa: F401  (fixture)


class FakeDoc:
    def __init__(self, coll, id_):
        self.coll, self.id = coll, id_

    @property
    def reference(self):
        return self

    @property
    def exists(self):
        return self.id in self.coll.docs

    def set(self, value, merge=False):
        self.coll.docs[self.id] = {**self.coll.docs.get(self.id, {}), **value} if merge else dict(value)

    def update(self, value):
        self.coll.docs[self.id].update(value)

    def get(self):
        return self

    def to_dict(self):
        return dict(self.coll.docs[self.id])


class FakeCollection:
    def __init__(self):
        self.docs = {}
        self.filters = []

    def document(self, id_):
        return FakeDoc(self, id_)

    def add(self, value):
        FakeDoc(self, uuid.uuid4().hex).set(value)

    def where(self, field, op, value):
        q = FakeCollection()
        q.docs, q.filters = self.docs, self.filters + [(field, value)]
        return q

    def stream(self):
        return [FakeDoc(self, k) for k, v in list(self.docs.items())
                if all(v.get(f) == val for f, val in self.filters)]


class FakeDB:
    def __init__(self):
        self.colls = {}

    def collection(self, name):
        return self.colls.setdefault(name, FakeCollection())


@pytest.fixture()
def fdb(data, monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(store, "_db", fake)
    monkeypatch.setattr(store, "_checked", True)
    return fake


def spring(n=10):
    return [sec("1", "BUIS 260", n), sec("2", "ACCT 211", 20), sec("3", "INSS 538", 5)]


def test_snapshot_and_final_documents(fdb):
    hist = en.save_snapshot("Spring 2027", "2026-12-16 06:50", spring())
    snap = en.snapshot(hist)
    doc_id = store.save_snapshot("Spring 2027", "2026-12-16 06:50", snap)
    doc = fdb.collection("snapshots").docs[doc_id]
    assert doc_id == "2027-spring_2026-12-16T0650"
    assert doc["totals"]["enrolled"] == 35 and len(doc["sections"]) == 3
    assert doc["by_subject"]["BUIS"]["enrolled"] == 10
    store.save_final("Spring 2027", "2027-05-11 06:50", snap, {"last_class_day": "2027-05-10"})
    fin = fdb.collection("finals").docs["2027-spring"]
    assert fin["totals"]["sections"] == 3 and {c["course"] for c in fin["by_course"]} == {"BUIS 260", "ACCT 211", "INSS 538"}
    assert store.has_final("Spring 2027") and not store.has_final("Fall 2027")


def test_failed_jobs_drive_retries(fdb, monkeypatch):
    listed = ["Fall 2026", "Spring 2027", "Summer 2027"]
    terms = {"Spring 2027": {"available": True}, "Summer 2027": {"available": False},
             "Fall 2026": {"available": True, "last_class_day": "2026-12-08"}}
    assert check_jobs.decide("retry")[0] is False
    store.record_failure("Spring 2027", "2026-12-16 06:50", "timeout")
    run, why = check_jobs.decide("retry")
    assert run and "Spring 2027" in why
    assert collect.pick_targets("retry", None, listed, terms) == ["Spring 2027"]
    assert store.resolve_failures("Spring 2027", "2026-12-16 08:50") == 1
    assert store.pending_failures() == []
    store.record_failure("class search", "2026-12-16 20:50", "site down")
    assert collect.pick_targets("retry", None, listed, terms) == \
        [t for t in listed if en.should_collect(t, terms, collect.TODAY)]


def test_final_due_once_after_last_class(fdb):
    terms = {"Fall 2026": {"available": True, "last_class_day": "2026-12-08"},
             "Spring 2027": {"available": True, "last_class_day": "2027-05-10"}}
    assert en.needs_final("Fall 2026", terms, date(2026, 12, 16))
    assert not en.needs_final("Spring 2027", terms, date(2026, 12, 16))
    assert not en.needs_final("Fall 2026", {"Fall 2026": {**terms["Fall 2026"], "final_stamp": "x"}}, date(2026, 12, 16))
    en.save_terms(terms)
    run, why = check_jobs.decide("final")
    assert run == (date.today() > date(2026, 12, 8)) and ("Fall 2026" in why or not run)


def test_final_email(fdb):
    hist = en.save_snapshot("Fall 2026", "2026-12-16 09:20", spring(30))
    en.save_final("Fall 2026", "2026-12-16 09:20", en.snapshot(hist))
    hist = en.save_snapshot("Fall 2025", "2025-12-16 09:20", spring(10))
    en.save_final("Fall 2025", "2025-12-16 09:20", en.snapshot(hist))
    config.LAST_RUN_FILE.write_text(json.dumps({"date": "2026-12-16 09:20", "mode": "final",
                                                "collected": ["Fall 2026"], "failed": []}))
    subject, body = notify.build_final_report()
    assert "final enrollment Fall 2026" in subject
    assert "55 seats taken" in body and "Compared with Fall 2025: +20 seats." in body


def test_without_firebase_everything_is_a_no_op(data, monkeypatch):
    monkeypatch.setattr(store, "_db", None)
    monkeypatch.setattr(store, "_checked", True)
    store.record_failure("Spring 2027", "x", "y")
    assert store.pending_failures() == [] and not store.has_final("Fall 2026")
    assert store.save_snapshot("Spring 2027", "x", en.snapshot(en.save_snapshot("Spring 2027", "x", spring()))) is None


def test_merge_data_from_two_runs(tmp_path):
    import commit_data
    theirs = {"Spring 2027": {"last_snapshot": "2026-12-16 06:50", "enrolled": 962},
              "Fall 2026": {"last_snapshot": "2026-12-16 00:57"}}
    ours = {"Spring 2027": {"last_snapshot": "2026-12-16 00:51", "enrolled": 950},
            "Fall 2026": {"last_snapshot": "2026-12-16 09:20", "final_stamp": "2026-12-16 09:20"}}
    m = commit_data.merge_terms(theirs, ours)
    assert m["Spring 2027"]["enrolled"] == 962 and m["Fall 2026"]["final_stamp"] == "2026-12-16 09:20"
    cols = "date,subject,catalog,section,class_nbr,enrolled\n"
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    a.write_text(cols + "d1,BUIS,260,001,1,10\nd2,BUIS,260,001,1,12\n")
    b.write_text(cols + "d1,BUIS,260,001,1,10\nd3,BUIS,260,001,1,14\n")
    assert list(commit_data.merge_csv(a, b)["date"]) == ["d1", "d2", "d3"]
