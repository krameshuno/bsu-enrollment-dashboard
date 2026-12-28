"""The built page's script must parse: one stray quote breaks the whole dashboard."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parent.parent / "docs" / "index.html"


@pytest.mark.skipif(not shutil.which("node") or not PAGE.exists(), reason="needs node and a built page")
def test_page_script_parses(tmp_path):
    scripts = re.findall(r"<script>(.*?)</script>", PAGE.read_text(), re.S)
    assert scripts
    for i, js in enumerate(scripts):
        f = tmp_path / f"page{i}.js"
        f.write_text(js)
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-800:]
