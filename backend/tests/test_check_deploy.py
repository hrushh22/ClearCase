"""scripts/check_deploy.py, the Health workflow's check, against a site served from a temp folder."""
import importlib.util
import json
import threading
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check_deploy", ROOT / "scripts" / "check_deploy.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture
def site(tmp_path):
    app = tmp_path / "ClearCase"
    (app / "demo" / "r").mkdir(parents=True)
    (app / "index.html").write_text('<html><div id="root"></div></html>')
    (app / "demo" / "r" / "d.json").write_text(json.dumps({"facts": [{"fact_id": "f1"}]}))

    def record(days_ago: float):
        built = datetime.now(timezone.utc) - timedelta(days=days_ago)
        (app / "demo" / "manifest.json").write_text(json.dumps({
            "case": "demo", "facts": 93, "commit": "abc1234", "built_at": built.isoformat(),
            "files": {"GET /api/digest?user=attorney": "r/d.json"}}))

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/ClearCase/", app, record
    server.shutdown()


def test_a_fresh_recording_passes(site, tmp_path):
    url, _, record = site
    record(2)
    rows, problems = check.check_site(url)
    assert problems == [] and "93 facts" in rows[1] and "2.0 days ago" in rows[1]
    assert check.main(["--site", url, "--out", str(tmp_path / "r.md")]) == 0
    assert "All good." in (tmp_path / "r.md").read_text()


def test_a_stale_or_missing_recording_fails(site):
    url, app, record = site
    record(12)
    assert check.check_site(url)[1] == ["the recording is 12 days old (the Pages workflow re-records it weekly)"]
    (app / "demo" / "manifest.json").unlink()
    assert check.check_site(url)[1] == ["the recorded demo case is missing (404)"]
    assert check.main(["--site", url]) == 1


def test_an_unreachable_server_is_reported_not_raised():
    rows, problems = check.check_api("http://127.0.0.1:9")  # nothing listens on the discard port
    assert rows == [] and problems and problems[0].startswith("the live server did not answer")
