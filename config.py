"""Settings for the AFISE dashboard (Bowie State course enrollment)."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("ENROLLMENT_DATA_DIR", ROOT / "data"))
TERMS_DIR = DATA_DIR / "terms"            # one CSV per term: a row per section per day
TERMS_FILE = DATA_DIR / "terms.json"      # every term seen, and whether it has classes yet
LAST_RUN_FILE = DATA_DIR / "last_run.json"
DEBUG_DIR = ROOT / "debug"                # screenshots when the collector gets stuck

# Bowie State's public class search (PeopleSoft Campus Solutions, no sign-in needed).
SEARCH_URL = ("https://pcs.bowiestate.edu/psc/csprdpubsrch/EMPLOYEE/SA/c/"
              "BW_CUSTOM_SR.BW_SSR_CLSRCH_FL.GBL")

APP_URL = os.environ.get("APP_URL", "https://afise-enrollment-dashboard.streamlit.app")
CHAT_URL = os.environ.get("CHAT_URL") or "https://afise-chat.sriram882004.workers.dev"   # Cloudflare Worker chat relay for the Firebase page (set once deployed)
HF_URL = "https://sriram882004-afise-enrollment-dashboard.static.hf.space"   # free copy on Hugging Face
PAGES_URL = "https://krameshuno.github.io/bsu-enrollment-dashboard/"          # free copy on GitHub Pages
FIREBASE_URL = "https://afise-enrollment.web.app"                              # free copy on Firebase Hosting

# Subjects tracked, in the order the dashboard shows them.
SUBJECTS = {
    "ACCT": "Accounting",
    "BUIS": "Business Information Systems",
    "ECON": "Economics",
    "FINA": "Finance",
    "INSS": "Information Systems (graduate)",
    "DANL": "Data Analytics",
}

# Collected too, but reported on their own and never counted in the AFISE totals.
EXTRA_SUBJECTS = {
    "PHIS": "Public Health Informatics",
    "PHIT": "Public Health Informatics and Technology",
}
# Collected too for the College of Business pages; never counted in AFISE or PHIS/PHIT totals.
COLLEGE_EXTRA_SUBJECTS = {
    "MGMT": "Management",
    "MKTG": "Marketing",
    "HURD": "Human Resource Development",
    "PUAD": "Public Administration",
}
ALL_SUBJECTS = {**SUBJECTS, **EXTRA_SUBJECTS, **COLLEGE_EXTRA_SUBJECTS}

# Colleges on the dashboard's Colleges tab: each lists its programs (subjects). The College of
# Business is every AFISE subject plus Management, Marketing, Human Resource Development and
# Public Administration.
COLLEGES = {
    "College of Business": {**SUBJECTS, **COLLEGE_EXTRA_SUBJECTS},
}

# Departments on the dashboard's Departments directory (single source of truth for adding more).
# Separate groups are reported on their own tabs and never counted in the department's headline totals.
DEPARTMENTS = {
    "AFISE": {
        "full_name": "Accounting, Business Information Systems, Data Analytics, Economics, Finance and Information Systems",
        "college": "College of Business",
        "subjects": dict(SUBJECTS),
        "separate_groups": {
            "PHIS & PHIT": dict(EXTRA_SUBJECTS),
        },
    },
}

# The faculty member whose own classes get a dedicated view (matched on surname).
FACULTY_NAME = "Sriram Srinivasan"
FACULTY_MATCH = "Srinivasan"

# Terms tracked. Winter is its own term, kept separate from Spring.
SEASONS = ("Winter", "Spring", "Summer", "Fall")
SEASON_ORDER = {"Winter": 0, "Spring": 1, "Summer": 2, "Fall": 3}

# A term stops being collected once its last class ended this many days ago; its
# history stays on file and in the dashboard's term menu.
STOP_AFTER_END_DAYS = 14

# Columns of a term's history file.
COLUMNS = [
    "date", "term", "subject", "catalog", "course", "title", "component", "units",
    "section", "class_nbr", "session", "status", "meetings", "start", "end",
    "instructor", "enrolled", "capacity", "waitlist", "waitlist_capacity",
    "location", "building", "room", "last_day_to_enroll", "instruction_mode",
]
