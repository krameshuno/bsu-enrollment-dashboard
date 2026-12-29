# AFISE dashboard

Enrollment for Bowie State AFISE courses.

Live dashboard: https://afise-enrollment-dashboard.streamlit.app

Copies without hosting branding (the same app running in the visitor's browser with stlite,
reading code and data from this repository on every visit; neither ever sleeps):
- Firebase Hosting: https://afise-enrollment.web.app (from `docs/`, deployed by `firebase_hosting.yml`)
- GitHub Pages: https://krameshuno.github.io/bsu-enrollment-dashboard/ (from `docs/`)
- Hugging Face: https://sriram882004-afise-enrollment-dashboard.static.hf.space
(a free static Hugging Face Space, `hf_space/`, that runs the same app in the visitor's browser
with stlite and reads code and data from this repository on every visit; static Spaces never sleep)

Every morning a GitHub Actions run reads Bowie State's public class search
(pcs.bowiestate.edu) for Accounting (ACCT), Business Information Systems (BUIS),
Economics (ECON), Finance (FINA), Information Systems (INSS) and Data Analytics (DANL), plus PHIS and
PHIT (reported on their own) and, for the College of Business pages, Management (MGMT), Marketing (MKTG),
Human Resource Development (HURD) and Public Administration (PUAD). None of those extra subjects count in
AFISE totals. It records each section's
status, meeting time, instructor, and Enrolled/Limit, saves the day's snapshot, and emails
every change since the previous day.

## How it works

The class search is a PeopleSoft page that keeps its state on the server, so `collect.py`
drives a headless Chromium browser with Playwright: it picks a term, picks a subject,
searches, and opens each class's Availability tab to read Enrolled/Limit.

The collector checks every Spring, Summer, and Fall term listed in the class search. A term
whose classes are not posted yet is checked again each day; the day its classes appear it
becomes available, the email announces it, and the dashboard opens on it. A term stops being
collected two weeks after its last class ends, and its history stays in the semester menu.

Data lives in the repository:

| File | Contents |
| --- | --- |
| `data/terms/<year>-<season>.csv` | one row per section per collection day |
| `data/terms.json` | every term seen, whether classes are posted, class dates, latest totals |
| `data/last_run.json` | what the last run collected and any term that failed |

## Dashboard

The sidebar picks the semester (any semester on file), the day to view, and the subjects.
The headline shows students enrolled (seats taken), seats filled, sections by status, and a
short written insight. Tabs: Overview (enrollment and fill by subject, heat maps of
students by meeting day and of section status), Courses (fill heat map for every course,
largest courses), Trends (enrollment over time and a course-by-day heat map), Changes,
All sections (sortable table with day and week changes, CSV download), and Compare
semesters (subject-by-semester heat map). Charts use D3 on a dark theme with the IBM
colorblind-safe palette.

## Colleges

The Colleges tab (after Departments) has a College of Business tile. It opens the same pages as AFISE
(overview with the college's share of university registrations and credit hours, growth, courses,
schedule, rooms, changes, all sections, semester comparison and a faculty search) over every College of
Business program: ACCT, BUIS, DANL, ECON, FINA, INSS, MGMT, MKTG, HURD and PUAD. Buttons at the top
include or leave out a program. A program the hourly collection has not read yet for a semester comes
from the all-subjects collection, with open or closed worked out from seats taken and no room yet.
Colleges and their programs are set in `config.py` (`COLLEGES`).

Every instructor pop-up (University faculty search, Combine programs, AFISE Faculty and College of
Business faculty) shows its charts in tabs, so each part fits the window without scrolling.

## Schedule

`update_enrollment.yml` runs twice a day, morning and night. If the class search is down or a term fails, the dashboard keeps the last good data and a retry runs two hours later (8:50 a.m. or 10:50 p.m.). An outside timer (cron-job.org) starts it on time with
`workflow_dispatch` and `trigger=outside-timer`; the GitHub schedule (6:50 a.m. and 8:50 p.m. New York
time) is a backup that stands down while the outside timer has run in the last 14 hours.
`keep_awake.yml` opens the dashboard every 4 hours so Streamlit Community Cloud does not put
it to sleep.

## Email

Add these repository secrets (Settings, Secrets and variables, Actions). Addresses and the
service URL stay out of the code.

| Secret | Meaning |
| --- | --- |
| `EMAIL_API_URL` | the email web service's URL |
| `EMAIL_SOURCE` | sender address the service sends from |
| `EMAIL_TO` | recipient address(es), comma-separated |

Without them the daily report is written to the run's summary page.

## Firebase storage (free Spark plan)

Every collection is also written to Cloud Firestore, which keeps the history outside the
repository for later analysis and prediction:

| Collection | Contents |
| --- | --- |
| `terms/{year-season}` | semester dates, availability, latest totals, final totals |
| `snapshots/{year-season}_{time}` | one document per run per semester with every section, totals, and per-subject sums |
| `finals/{year-season}` | the semester's final enrollment, taken once the morning after its last class day, with per-course sums |
| `failed_jobs/{id}` | a collection that failed (term, time, error); `pending` until a retry succeeds, then `resolved` |

Firestore on the free plan cannot start a job by itself (that needs Cloud Functions on the
paid plan), so the retry runs at 8:50 a.m. and 10:50 p.m. read `failed_jobs`, collect only
the failed semesters, and mark them resolved. `final_enrollment.yml` checks every morning
whether a semester has ended without its final collection. A day of runs costs about ten
writes, far inside the free plan's 20,000 writes per day and 1 GB of storage.

Setup: create a Firebase project on the Spark plan, add a Cloud Firestore database, create a
service account key (Project settings, Service accounts, Generate new private key), and save
the whole JSON file as the repository secret `FIREBASE_SERVICE_ACCOUNT`. Then run the
"Upload history to Firebase" workflow once to copy the data collected so far. Without the
secret everything still works from the CSV files in `data/`, and finals are also kept in
`data/finals/`.

## Running locally

```
pip install -r requirements-dev.txt
python -m playwright install chromium
python collect.py "Spring 2027"      # one term; no argument = all running and upcoming terms
streamlit run app.py
pytest
```
