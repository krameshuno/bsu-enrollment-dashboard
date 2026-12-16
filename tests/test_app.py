"""The dashboard renders from a small fake history (no network)."""

from streamlit.testing.v1 import AppTest

import config
import enrollment as en
from tests.test_enrollment import sec


def test_app_renders(tmp_path, monkeypatch):
    monkeypatch.setenv("ENROLLMENT_DATA_DIR", str(tmp_path))
    for name, val in (("DATA_DIR", tmp_path), ("TERMS_DIR", tmp_path / "terms"),
                      ("TERMS_FILE", tmp_path / "terms.json")):
        monkeypatch.setattr(config, name, val)
    en.save_snapshot("Fall 2026", "2026-12-10", [sec("7", "ACCT 211", 30, 30, "Closed")])
    for day, n in (("2026-12-14 06:50", 10), ("2026-12-15 06:50", 12), ("2026-12-15 20:50", 13), ("2026-12-16 06:50", 15)):
        en.save_snapshot("Spring 2027", day, [
            dict(sec("1", "BUIS 260", n), meetings="Mon Wed Fri : 9:00 AM-9:50 AM",
                 location="Business & Grad Studies-L3216", building="Business & Grad Studies", room="L3216"),
            dict(sec("2", "ACCT 211", 20, 25), meetings="Tue Thu : 11:00 AM-12:15 PM",
                 location="Business & Grad Studies-L2206", building="Business & Grad Studies", room="L2206"),
            dict(sec("3", "INSS 538", 8, 20), instructor="S Srinivasan"), sec("4", "FINA 331", n // 2),
            sec("5", "ECON 211", 22, 22, "Closed"),
            dict(sec("6", "PHIT 485", 12, 20), instructor="S Srinivasan"), sec("7", "PHIS 301", 9, 25)])
    en.save_terms({"Fall 2026": {"available": True, "last_snapshot": "2026-12-10"},
                   "Spring 2027": {"available": True, "last_snapshot": "2026-12-16 06:50",
                                   "first_class_day": "2027-01-25", "last_class_day": "2027-05-10"},
                   "Summer 2027": {"available": False}})
    at = AppTest.from_file("../app.py", default_timeout=120).run()
    assert not at.exception, at.exception
    assert at.sidebar.selectbox[0].value == "Spring 2027"
    assert at.metric[0].value == "72"                      # PHIS and PHIT are not in the AFISE total
    texts = " ".join(m.value for m in at.metric)
    assert "21" in texts and "20" in texts                 # PHIS+PHIT 21 students; Srinivasan 8+12=20
    assert "BUIS 260" in at.info[0].value or "ECON" in at.info[0].value
    assert any(sb.label == "Room" for sb in at.selectbox)
    at.sidebar.selectbox[0].set_value("Fall 2026").run()
    assert not at.exception, at.exception
