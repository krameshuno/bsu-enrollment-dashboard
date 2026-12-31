"""Optional NRP-managed Milvus vector database sync for BSU enrollment data.

Mirrors the same data stored in Firebase (Cloud Firestore) and data/ CSVs into a
Milvus collection so historical snapshots, sections, subjects, and university-wide
totals can also be queried semantically via NRP.

Environment variables (GitHub Secrets or local .env):
    MILVUS_URI         optional, default: https://milvus.nrp-nautilus.io:50051
    MILVUS_USER        NRP Milvus username (required to sync)
    MILVUS_PASSWORD    NRP Milvus password (required to sync; generate in NRP portal)
    MILVUS_DB          optional, Milvus database name (group dashes -> underscores)
    MILVUS_COLLECTION  optional, default: bsu_enrollment
    NRP_API_KEY        NRP LLM API key for /embeddings (required to sync)
    NRP_BASE_URL       optional, default: https://ellm.nrp-nautilus.io/v1
    NRP_EMBED_MODEL    optional; auto-discovers an embedding model from /models if unset

Without MILVUS_USER, MILVUS_PASSWORD, and NRP_API_KEY, this script prints a short
skip message and exits 0 so workflows and local runs are never affected.

Usage:
    python milvus_sync.py             # embed and upsert all records into Milvus
    python milvus_sync.py --dry-run   # build and inspect records locally (no network)
    python milvus_sync.py --limit 10  # upsert only the first 10 records (smoke test)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import requests

import config
import enrollment as en

DEFAULT_MILVUS_URI = "https://milvus.nrp-nautilus.io:50051"
DEFAULT_COLLECTION = "bsu_enrollment"
DEFAULT_NRP_BASE = "https://ellm.nrp-nautilus.io/v1"
BATCH_SIZE = 32
MAX_TEXT_LEN = 7500


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean_str(val: Any, default: str = "") -> str:
    if val is None:
        return default
    if isinstance(val, float) and pd.isna(val):
        return default
    s = str(val).strip()
    return s if s and s.lower() != "nan" else default


def _clean_int(val: Any, default: int = 0) -> int:
    try:
        if val is None or (isinstance(val, float) and pd.isna(val)):
            return default
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _doc_id(prefix: str, *parts: str) -> str:
    raw = "|".join([prefix, *parts])
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
    return f"{prefix}_{digest}"


def _subject_scope(subject: str) -> str:
    s = subject.upper().strip()
    if s in config.SUBJECTS:
        return "AFISE"
    if s in config.EXTRA_SUBJECTS:
        return "PHIS_PHIT"
    if s in config.COLLEGE_EXTRA_SUBJECTS:
        return "COB_EXTRA"
    return "UNIVERSITY"


def _latest_snapshot(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty or "date" not in df.columns:
        return df
    latest = str(df["date"].astype(str).max())
    return df[df["date"].astype(str) == latest].copy()


def _truncate(text: str, limit: int = MAX_TEXT_LEN) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _make_record(
    rec_id: str,
    term: str,
    kind: str,
    scope: str,
    subject: str,
    instructor: str,
    text: str,
    updated_at: str,
) -> dict[str, Any]:
    return {
        "id": rec_id[:128],
        "term": _clean_str(term)[:64],
        "kind": _clean_str(kind)[:48],
        "scope": _clean_str(scope)[:32],
        "subject": _clean_str(subject).upper()[:16],
        "instructor": _clean_str(instructor)[:128],
        "updated_at": _clean_str(updated_at)[:40],
        "text": _truncate(text.strip()),
    }


def _term_slug_map() -> dict[str, str]:
    terms_file = config.TERMS_FILE
    if not terms_file.exists():
        return {}
    data = json.loads(terms_file.read_text(encoding="utf-8"))
    return {en.term_slug(name): name for name in data}


def build_records() -> list[dict[str, Any]]:
    """Build deterministic semantic records from the same data stored in Firebase/CSVs."""
    updated_at = _now_iso()
    records: list[dict[str, Any]] = []
    slug_to_term = _term_slug_map()

    # 1. Term overview summaries (from data/terms.json + optional docs/ctx/<slug>-summary.txt)
    if config.TERMS_FILE.exists():
        terms_data = json.loads(config.TERMS_FILE.read_text(encoding="utf-8"))
        for term, info in sorted(terms_data.items()):
            slug = en.term_slug(term)
            lines = [
                f"Term: {term}",
                f"Available: {info.get('available')}",
                f"Classes: {info.get('first_class_day', 'n/a')} to {info.get('last_class_day', 'n/a')}",
                f"Last checked: {info.get('last_checked', 'n/a')} (snapshot: {info.get('last_snapshot', 'n/a')})",
                (
                    f"AFISE totals (excluding PHIS/PHIT): {info.get('enrolled', 0)} registrations, "
                    f"{info.get('capacity', 0)} seats, {info.get('sections', 0)} sections."
                ),
            ]
            if info.get("phis_phit_sections") is not None:
                lines.append(
                    f"PHIS & PHIT (reported separately, NOT in AFISE totals): "
                    f"{info.get('phis_phit_enrolled', 0)} registrations, "
                    f"{info.get('phis_phit_sections', 0)} sections."
                )
            if info.get("final_enrolled") is not None:
                lines.append(
                    f"Final AFISE snapshot ({info.get('final_stamp', 'n/a')}): "
                    f"{info.get('final_enrolled', 0)} registrations, "
                    f"{info.get('final_capacity', 0)} seats, "
                    f"{info.get('final_sections', 0)} sections."
                )
            ctx_summary = config.ROOT / "docs" / "ctx" / f"{slug}-summary.txt"
            if ctx_summary.exists():
                extra = ctx_summary.read_text(encoding="utf-8", errors="replace").strip()
                if extra:
                    lines.append("")
                    lines.append(extra[:4500])
            records.append(
                _make_record(
                    _doc_id("term", slug),
                    term,
                    "term_summary",
                    "AFISE",
                    "",
                    "",
                    "\n".join(lines),
                    updated_at,
                )
            )

    # Track subjects already represented by detailed term snapshots so university_section
    # records complement rather than duplicate them.
    covered_subjects_by_term: dict[str, set[str]] = {}

    # 2. Latest subject summaries and section records from data/terms/*.csv
    if config.TERMS_DIR.exists():
        for csv_path in sorted(config.TERMS_DIR.glob("*.csv")):
            slug = csv_path.stem
            term = slug_to_term.get(slug, slug)
            df = pd.read_csv(csv_path, low_memory=False)
            if df.empty:
                continue
            snap = _latest_snapshot(df)
            if snap.empty:
                continue
            if "term" in snap.columns:
                t_val = _clean_str(snap["term"].iloc[0])
                if t_val:
                    term = t_val
            snap_date = _clean_str(snap["date"].iloc[0]) if "date" in snap.columns else ""
            covered_subjects_by_term[slug] = set(
                snap["subject"].astype(str).str.upper().str.strip().unique()
            ) if "subject" in snap.columns else set()

            # Subject summaries
            if "subject" in snap.columns:
                for subj, grp in snap.groupby(snap["subject"].astype(str).str.upper().str.strip()):
                    scope = _subject_scope(subj)
                    enr = _clean_int(grp["enrolled"].sum()) if "enrolled" in grp.columns else 0
                    cap = _clean_int(grp["capacity"].sum()) if "capacity" in grp.columns else 0
                    fill = f"{(enr / cap * 100):.1f}%" if cap > 0 else "n/a"
                    courses = grp["course"].nunique() if "course" in grp.columns else len(grp)
                    note = (
                        " (kept separate; NOT counted in AFISE totals)"
                        if scope == "PHIS_PHIT"
                        else (" (College of Business extra; NOT counted in AFISE totals)" if scope == "COB_EXTRA" else "")
                    )
                    text = (
                        f"Subject summary for {term} — {subj} ({config.ALL_SUBJECTS.get(subj, subj)}) "
                        f"[{scope}{note}]. Snapshot: {snap_date}. "
                        f"Registrations: {enr}, Seats: {cap}, Fill: {fill}, "
                        f"Sections: {len(grp)}, Courses: {courses}."
                    )
                    records.append(
                        _make_record(
                            _doc_id("subj", slug, subj),
                            term,
                            "subject_summary",
                            scope,
                            subj,
                            "",
                            text,
                            snap_date or updated_at,
                        )
                    )

            # Section-level records
            for _, row in snap.iterrows():
                subj = _clean_str(row.get("subject")).upper()
                scope = _subject_scope(subj)
                course = _clean_str(row.get("course")) or f"{subj} {_clean_str(row.get('catalog'))}".strip()
                title = _clean_str(row.get("title"))
                sec = _clean_str(row.get("section"))
                class_nbr = _clean_str(row.get("class_nbr")) or f"{course}_{sec}"
                instr = _clean_str(row.get("instructor"), "TBA")
                enr = _clean_int(row.get("enrolled"))
                cap = _clean_int(row.get("capacity"))
                status = _clean_str(row.get("status"))
                mode = _clean_str(row.get("instruction_mode"))
                meetings = _clean_str(row.get("meetings"))
                loc = _clean_str(row.get("location"))
                comp = _clean_str(row.get("component"))
                units = _clean_str(row.get("units"))
                scope_note = " (not in AFISE totals)" if scope != "AFISE" else ""
                text = (
                    f"{term} | {course} sec {sec} (class {class_nbr}) — {title} [{scope}{scope_note}]. "
                    f"Instructor: {instr}. Enrolled: {enr}/{cap}. Status: {status or 'n/a'}. "
                    f"Format: {mode or comp or 'n/a'}. Units: {units or 'n/a'}. "
                    f"Schedule: {meetings or 'TBA'}. Location: {loc or 'TBA'}. "
                    f"Snapshot: {snap_date}."
                )
                records.append(
                    _make_record(
                        _doc_id("sec", slug, subj, class_nbr),
                        term,
                        "section",
                        scope,
                        subj,
                        instr,
                        text,
                        snap_date or updated_at,
                    )
                )

    # 3. Final enrollment summaries from data/finals/*.csv
    finals_dir = config.DATA_DIR / "finals"
    if finals_dir.exists():
        for csv_path in sorted(finals_dir.glob("*.csv")):
            slug = csv_path.stem
            term = slug_to_term.get(slug, slug)
            df = pd.read_csv(csv_path, low_memory=False)
            if df.empty:
                continue
            if "term" in df.columns:
                t_val = _clean_str(df["term"].iloc[0])
                if t_val:
                    term = t_val
            stamp = _clean_str(df["date"].iloc[0]) if "date" in df.columns else ""
            afise_df = df[df["subject"].astype(str).str.upper().isin(config.SUBJECTS)] if "subject" in df.columns else df
            extra_df = df[df["subject"].astype(str).str.upper().isin(config.EXTRA_SUBJECTS)] if "subject" in df.columns else df.iloc[0:0]
            subj_lines = []
            if "subject" in df.columns:
                for subj, grp in df.groupby(df["subject"].astype(str).str.upper().str.strip()):
                    subj_lines.append(
                        f"- {subj} [{_subject_scope(subj)}]: {_clean_int(grp['enrolled'].sum())}/{_clean_int(grp['capacity'].sum())} "
                        f"across {len(grp)} sections"
                    )
            text = (
                f"Final enrollment record for {term} (taken {stamp}). "
                f"AFISE final totals (excluding PHIS/PHIT): {_clean_int(afise_df['enrolled'].sum())}/{_clean_int(afise_df['capacity'].sum())} "
                f"across {len(afise_df)} sections. "
                f"PHIS/PHIT final totals (separate): {_clean_int(extra_df['enrolled'].sum())}/{_clean_int(extra_df['capacity'].sum())} "
                f"across {len(extra_df)} sections.\nBy subject:\n" + "\n".join(subj_lines)
            )
            records.append(
                _make_record(
                    _doc_id("final", slug),
                    term,
                    "final_summary",
                    "AFISE",
                    "",
                    "",
                    text,
                    stamp or updated_at,
                )
            )

    # 4. University-wide subject totals from data/university/*.csv
    uni_dir = config.DATA_DIR / "university"
    if uni_dir.exists():
        for csv_path in sorted(uni_dir.glob("*.csv")):
            slug = csv_path.stem
            term = slug_to_term.get(slug, slug)
            df = pd.read_csv(csv_path, low_memory=False)
            if df.empty:
                continue
            snap = _latest_snapshot(df)
            if snap.empty:
                continue
            if "term" in snap.columns:
                t_val = _clean_str(snap["term"].iloc[0])
                if t_val:
                    term = t_val
            day = _clean_str(snap["date"].iloc[0]) if "date" in snap.columns else ""
            total_enr = _clean_int(snap["enrolled"].sum()) if "enrolled" in snap.columns else 0
            total_cap = _clean_int(snap["capacity"].sum()) if "capacity" in snap.columns else 0
            total_sec = _clean_int(snap["sections"].sum()) if "sections" in snap.columns else 0
            records.append(
                _make_record(
                    _doc_id("uni_term", slug),
                    term,
                    "university_summary",
                    "UNIVERSITY",
                    "",
                    "",
                    (
                        f"University-wide enrollment totals for {term} as of {day}: "
                        f"{total_enr} registrations, {total_cap} seats, {total_sec} sections "
                        f"across {len(snap)} subjects."
                    ),
                    day or updated_at,
                )
            )
            for _, row in snap.iterrows():
                subj = _clean_str(row.get("subject")).upper()
                if not subj:
                    continue
                enr = _clean_int(row.get("enrolled"))
                cap = _clean_int(row.get("capacity"))
                secs = _clean_int(row.get("sections"))
                cr = _clean_str(row.get("credit_hours"))
                text = (
                    f"University subject total for {term} — {subj} (as of {day}). "
                    f"Registrations: {enr}, Seats: {cap}, Sections: {secs}, Credit hours: {cr or 'n/a'}."
                )
                records.append(
                    _make_record(
                        _doc_id("uni_subj", slug, subj),
                        term,
                        "university_subject",
                        "UNIVERSITY",
                        subj,
                        "",
                        text,
                        day or updated_at,
                    )
                )

    # 5. University-wide sections (skip *-prev.csv and subjects already in data/terms/*.csv)
    uni_sec_dir = uni_dir / "sections"
    if uni_sec_dir.exists():
        for csv_path in sorted(uni_sec_dir.glob("*.csv")):
            if csv_path.stem.endswith("-prev"):
                continue
            slug = csv_path.stem
            term = slug_to_term.get(slug, slug)
            covered = covered_subjects_by_term.get(slug, set())
            df = pd.read_csv(csv_path, low_memory=False)
            if df.empty:
                continue
            if "term" in df.columns:
                t_val = _clean_str(df["term"].iloc[0])
                if t_val:
                    term = t_val
            for _, row in df.iterrows():
                subj = _clean_str(row.get("subject")).upper()
                if not subj or subj in covered:
                    continue
                catalog = _clean_str(row.get("catalog"))
                title = _clean_str(row.get("title"))
                sec = _clean_str(row.get("section"))
                class_nbr = _clean_str(row.get("class_nbr")) or f"{subj}_{catalog}_{sec}"
                instr = _clean_str(row.get("instructor"), "TBA")
                enr = _clean_int(row.get("enrolled"))
                cap = _clean_int(row.get("capacity"))
                meetings = _clean_str(row.get("meetings"))
                comp = _clean_str(row.get("component"))
                units = _clean_str(row.get("units"))
                day = _clean_str(row.get("date"))
                text = (
                    f"{term} | {subj} {catalog} sec {sec} (class {class_nbr}) — {title} [UNIVERSITY]. "
                    f"Instructor: {instr}. Enrolled: {enr}/{cap}. "
                    f"Component: {comp or 'n/a'}. Units: {units or 'n/a'}. "
                    f"Schedule: {meetings or 'TBA'}. Snapshot: {day}."
                )
                records.append(
                    _make_record(
                        _doc_id("uni_sec", slug, subj, class_nbr),
                        term,
                        "university_section",
                        "UNIVERSITY",
                        subj,
                        instr,
                        text,
                        day or updated_at,
                    )
                )

    # 6. Last run status / failures (from data/last_run.json)
    if config.LAST_RUN_FILE.exists():
        try:
            lr = json.loads(config.LAST_RUN_FILE.read_text(encoding="utf-8"))
            records.append(
                _make_record(
                    _doc_id("last_run", "enrollment"),
                    "",
                    "run_status",
                    "SYSTEM",
                    "",
                    "",
                    f"Latest enrollment collector status: {json.dumps(lr, ensure_ascii=False)[:3500]}",
                    _clean_str(lr.get("stamp") or lr.get("updated"), updated_at),
                )
            )
        except Exception:
            pass

    return records


def _discover_embed_model(base_url: str, api_key: str) -> str:
    configured = os.environ.get("NRP_EMBED_MODEL", "").strip()
    if configured:
        return configured
    headers = {"Authorization": f"Bearer {api_key}"}
    resp = requests.get(f"{base_url.rstrip('/')}/models", headers=headers, timeout=20)
    resp.raise_for_status()
    ids = [m.get("id", "") for m in resp.json().get("data", []) if m.get("id")]
    embed_candidates = [m for m in ids if "embed" in m.lower() or "bge" in m.lower() or "nomic" in m.lower()]
    if not embed_candidates:
        raise RuntimeError(
            "Could not auto-discover an embedding model on NRP /models. "
            "Set NRP_EMBED_MODEL explicitly."
        )
    # Prefer smaller/faster general embedding models when multiple exist.
    embed_candidates.sort(key=lambda m: (0 if "qwen" in m.lower() else 1, len(m)))
    return embed_candidates[0]


def _embed_batch(base_url: str, api_key: str, model: str, texts: list[str]) -> list[list[float]]:
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {"model": model, "input": texts}
    last_err: Exception | None = None
    for attempt in range(1, 4):
        try:
            resp = requests.post(
                f"{base_url.rstrip('/')}/embeddings",
                headers=headers,
                json=payload,
                timeout=45,
            )
            resp.raise_for_status()
            data = sorted(resp.json()["data"], key=lambda d: d["index"])
            return [d["embedding"] for d in data]
        except Exception as exc:
            last_err = exc
            if attempt < 3:
                time.sleep(attempt * 2)
    raise RuntimeError(f"NRP embedding request failed after 3 attempts: {last_err}") from last_err


def _ensure_collection(client: Any, collection: str, dim: int) -> None:
    if client.has_collection(collection):
        return
    from pymilvus import DataType

    schema = client.create_schema(auto_id=False, enable_dynamic_field=True)
    schema.add_field(field_name="id", datatype=DataType.VARCHAR, is_primary=True, max_length=128)
    schema.add_field(field_name="vector", datatype=DataType.FLOAT_VECTOR, dim=dim)
    schema.add_field(field_name="term", datatype=DataType.VARCHAR, max_length=64)
    schema.add_field(field_name="kind", datatype=DataType.VARCHAR, max_length=48)
    schema.add_field(field_name="scope", datatype=DataType.VARCHAR, max_length=32)
    schema.add_field(field_name="subject", datatype=DataType.VARCHAR, max_length=16)
    schema.add_field(field_name="instructor", datatype=DataType.VARCHAR, max_length=128)
    schema.add_field(field_name="updated_at", datatype=DataType.VARCHAR, max_length=40)
    schema.add_field(field_name="text", datatype=DataType.VARCHAR, max_length=8192)

    index_params = client.prepare_index_params()
    index_params.add_index(field_name="vector", index_type="AUTOINDEX", metric_type="COSINE")
    client.create_collection(
        collection_name=collection,
        schema=schema,
        index_params=index_params,
    )
    print(f"Created Milvus collection '{collection}' (dim={dim}, metric=COSINE).")


def sync(dry_run: bool = False, limit: int | None = None) -> int:
    records = build_records()
    if limit is not None and limit >= 0:
        records = records[:limit]

    counts = Counter(r["kind"] for r in records)
    print(f"Prepared {len(records)} BSU enrollment records for Milvus: {dict(counts)}")

    if dry_run:
        for sample in records[:2]:
            print(
                f"  [sample {sample['kind']} | {sample['scope']} | {sample['id']}] "
                f"{sample['text'][:220]}"
            )
        print("Dry run complete; no network calls made.")
        return 0

    user = os.environ.get("MILVUS_USER", "").strip()
    password = os.environ.get("MILVUS_PASSWORD", "").strip()
    api_key = os.environ.get("NRP_API_KEY", "").strip()
    if not (user and password and api_key):
        missing = [
            name
            for name, val in [
                ("MILVUS_USER", user),
                ("MILVUS_PASSWORD", password),
                ("NRP_API_KEY", api_key),
            ]
            if not val
        ]
        print(
            f"NRP Milvus sync skipped (missing secret(s): {', '.join(missing)}); "
            "Firebase/CSV storage remains active."
        )
        return 0

    if not records:
        print("No records to sync to Milvus.")
        return 0

    uri = os.environ.get("MILVUS_URI", "").strip() or DEFAULT_MILVUS_URI
    db_name = os.environ.get("MILVUS_DB", "").strip()
    collection = os.environ.get("MILVUS_COLLECTION", "").strip() or DEFAULT_COLLECTION
    base_url = os.environ.get("NRP_BASE_URL", "").strip() or DEFAULT_NRP_BASE

    model = _discover_embed_model(base_url, api_key)
    print(f"Using NRP embedding model: {model}")

    from pymilvus import MilvusClient

    client_kwargs: dict[str, Any] = {"uri": uri, "token": f"{user}:{password}"}
    if db_name:
        client_kwargs["db_name"] = db_name
    client = MilvusClient(**client_kwargs)

    upserted = 0
    ensured = False
    for start in range(0, len(records), BATCH_SIZE):
        batch = records[start : start + BATCH_SIZE]
        vectors = _embed_batch(base_url, api_key, model, [r["text"] for r in batch])
        if not ensured:
            _ensure_collection(client, collection, len(vectors[0]))
            ensured = True
        rows = [{**rec, "vector": vec} for rec, vec in zip(batch, vectors)]
        client.upsert(collection_name=collection, data=rows)
        upserted += len(rows)

    print(
        f"Synced {upserted} records to NRP Milvus collection '{collection}'"
        f"{f' (db={db_name})' if db_name else ''}."
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync BSU enrollment data to NRP-managed Milvus.")
    parser.add_argument("--dry-run", action="store_true", help="Build records locally without connecting.")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of records (for smoke tests).")
    args = parser.parse_args()
    return sync(dry_run=args.dry_run, limit=args.limit)


if __name__ == "__main__":
    sys.exit(main())
