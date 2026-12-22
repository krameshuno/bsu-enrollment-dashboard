"""Firebase (Cloud Firestore, free Spark plan) storage for enrollment history.

Collections:
    terms/{slug}                 one document per semester: dates, availability, latest totals
    snapshots/{slug}_{stamp}     one document per collection run per semester (all sections)
    finals/{slug}                the semester's final enrollment, taken once after classes end
    failed_jobs/{auto id}        a collection that failed; status "pending" until a retry works

Each snapshot is a single document holding every section, so a day of collection costs
about ten writes, far inside the free plan (20,000 writes and 1 GB per day/project).

Credentials come from the FIREBASE_SERVICE_ACCOUNT secret (the service account JSON).
Without it, every function here does nothing and the CSV files in data/ remain the record.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import pandas as pd

import enrollment as en

_db = None
_checked = False


def db():
    """The Firestore client, or None when Firebase is not configured."""
    global _db, _checked
    if _checked:
        return _db
    _checked = True
    raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT", "").strip()
    if not raw:
        print("Firebase not configured (add the FIREBASE_SERVICE_ACCOUNT secret); using CSV files only.")
        return None
    import firebase_admin
    from firebase_admin import credentials, firestore
    cred = credentials.Certificate(json.loads(raw))
    app = firebase_admin.initialize_app(cred) if not firebase_admin._apps else firebase_admin.get_app()
    _db = firestore.client(app)
    return _db


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _doc_id(term: str, stamp: str) -> str:
    return f"{en.term_slug(term)}_{stamp.replace(' ', 'T').replace(':', '')}"


def _clean(records: list[dict]) -> list[dict]:
    """Firestore takes no NaN: blank values become None."""
    out = []
    for r in records:
        out.append({k: (None if isinstance(v, float) and pd.isna(v) else v) for k, v in r.items()})
    return out


def _summary(snap: pd.DataFrame) -> dict:
    subj = en.by_subject(snap)
    return {
        "totals": en.totals(en.afise(snap)),              # AFISE subjects only
        "phis_phit_totals": en.totals(en.extra(snap)),     # kept separate from AFISE
        "by_subject": {s: {"enrolled": int(r["enrolled"]), "capacity": int(r["capacity"]),
                           "sections": int(r["sections"]), "courses": int(r["courses"])}
                       for s, r in subj.iterrows()},
    }


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------
def save_term(term: str, info: dict) -> None:
    client = db()
    if client is None:
        return
    client.collection("terms").document(en.term_slug(term)).set(
        {"term": term, **{k: v for k, v in info.items()}, "updated": _now()}, merge=True)


def save_snapshot(term: str, stamp: str, snap: pd.DataFrame, kind: str = "daily") -> str | None:
    """Store one collection of a semester as a single document."""
    client = db()
    if client is None or snap.empty:
        return None
    doc_id = _doc_id(term, stamp)
    client.collection("snapshots").document(doc_id).set({
        "term": term, "slug": en.term_slug(term), "stamp": stamp, "kind": kind,
        "saved": _now(), **_summary(snap),
        "sections": _clean(snap.drop(columns=["date", "term"], errors="ignore").to_dict("records")),
    })
    return doc_id


def save_final(term: str, stamp: str, snap: pd.DataFrame, info: dict) -> None:
    """The semester's final numbers, kept for comparing semesters and predicting the next."""
    client = db()
    if client is None or snap.empty:
        return
    courses = en.by_course(snap)
    client.collection("finals").document(en.term_slug(term)).set({
        "term": term, "slug": en.term_slug(term), "stamp": stamp, "saved": _now(),
        "first_class_day": info.get("first_class_day"), "last_class_day": info.get("last_class_day"),
        **_summary(snap),
        "by_course": _clean(courses.to_dict("records")),
        "sections": _clean(snap.drop(columns=["date", "term"], errors="ignore").to_dict("records")),
    })


def record_failure(term: str, stamp: str, error: str, job: str = "daily") -> None:
    client = db()
    if client is None:
        return
    client.collection("failed_jobs").add({
        "term": term, "job": job, "stamp": stamp, "error": str(error)[:1500],
        "status": "pending", "created": _now()})


def pending_failures() -> list[dict]:
    """Failed collections not yet retried successfully."""
    client = db()
    if client is None:
        return []
    docs = client.collection("failed_jobs").where("status", "==", "pending").stream()
    return [{"id": d.id, **d.to_dict()} for d in docs]


def resolve_failures(term: str, stamp: str) -> int:
    """Mark a semester's pending failures resolved after a collection succeeds."""
    client = db()
    if client is None:
        return 0
    n = 0
    for d in client.collection("failed_jobs").where("status", "==", "pending").stream():
        data = d.to_dict()
        if data.get("term") in (term, "class search"):
            d.reference.update({"status": "resolved", "resolved": _now(), "resolved_by": stamp})
            n += 1
    return n


def has_final(term: str) -> bool:
    client = db()
    if client is None:
        return False
    return client.collection("finals").document(en.term_slug(term)).get().exists


def save_university(term: str, day: str, totals: pd.DataFrame) -> None:
    """University-wide totals per subject for one day (kept apart from the AFISE records):
    university/<term>__<day>. Overwritten by later runs on the same day."""
    client = db()
    if client is None:
        return
    client.collection("university").document(_doc_id(term, day)).set({
        "term": term, "date": day, "saved_at": _now(),
        "registrations": int(totals["enrolled"].sum()), "sections": int(totals["sections"].sum()),
        "credit_hours": float(totals["credit_hours"].sum()) if "credit_hours" in totals else None,
        "subjects": _clean(totals[[c for c in ["subject", "sections", "enrolled", "capacity", "credit_hours"]
                                   if c in totals]].to_dict("records")),
    })
