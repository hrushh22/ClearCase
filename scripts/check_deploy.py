"""Checks the published demo from outside, the way a visitor reaches it, and reports in Markdown.

    python scripts/check_deploy.py --site https://<owner>.github.io/ClearCase/ --api https://<service>.onrender.com

Site (GitHub Pages): the app loads and the recorded demo case is there and recent. API (the live server): it answers
(after a cold start, if it was asleep: the time is reported), serves the case, and its last sync did not fail.
Exits 1 if anything is wrong. The Health workflow runs it on a schedule (.github/workflows/health.yml).
Standard library only.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

STALE_DAYS = 10  # Pages re-records the case weekly ("days ago" and "overdue" are worked out then)
WAKE_TIMEOUT_S = 180  # a free host holds the first request while it starts


def fetch(url: str, timeout: float = 30) -> tuple[int, bytes, float]:
    t = time.monotonic()
    req = urllib.request.Request(url, headers={"User-Agent": "clearcase-health-check"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), time.monotonic() - t
    except urllib.error.HTTPError as e:
        return e.code, e.read(), time.monotonic() - t


def age_days(iso: str) -> float:
    return (datetime.now(timezone.utc) - datetime.fromisoformat(iso.replace("Z", "+00:00"))).total_seconds() / 86400


def check_site(site: str) -> tuple[list[str], list[str]]:
    rows, problems = [], []
    site = site.rstrip("/") + "/"
    status, body, s = fetch(site)
    ok = status == 200 and b'<div id="root">' in body
    rows.append(f"| Site | {site} | {'ok' if ok else f'HTTP {status}'} | {s * 1000:.0f} ms |")
    if not ok:
        return rows, problems + [f"the site did not load ({status})"]
    status, body, s = fetch(site + "demo/manifest.json")
    if status != 200:
        return rows, problems + [f"the recorded demo case is missing ({status})"]
    m = json.loads(body)
    days = age_days(m["built_at"])
    rows.append(f"| Recorded case | {m['case']}, {m['facts']} facts, commit {m['commit']} | recorded {days:.1f} days ago | {s * 1000:.0f} ms |")
    status, body, _ = fetch(site + "demo/" + m["files"]["GET /api/digest?user=attorney"])
    if status != 200 or not json.loads(body).get("facts"):
        problems.append(f"the recorded digest did not load ({status})")
    if days > STALE_DAYS:
        problems.append(f"the recording is {days:.0f} days old (the Pages workflow re-records it weekly)")
    return rows, problems


def check_api(api: str) -> tuple[list[str], list[str]]:
    rows, problems = [], []
    api = api.rstrip("/")
    try:
        status, body, s = fetch(api + "/api/health", timeout=WAKE_TIMEOUT_S)
    except OSError as e:  # includes timeouts
        return rows, [f"the live server did not answer within {WAKE_TIMEOUT_S} s ({e})"]
    if status != 200:
        return rows, [f"the live server answered {status}"]
    status, body, _ = fetch(api + "/api/health/details")
    d = json.loads(body) if status == 200 else {}
    data = d.get("data", {})
    up = d.get("uptime_s")
    woke = "" if up is None else "cold start, " if up <= s + 30 else "awake, "  # it started for this request
    rows.append(f"| Live server | {api} | {woke}answered in {s:.1f} s | commit {d.get('commit')}, up {up} s |")
    pre = data.get("prebuilt") or {}
    rows.append(f"| Case | source {data.get('source')}, public demo {data.get('public_demo')}, "
                f"prebuilt {pre.get('facts')} facts | retrieval {d.get('retrieval', {}).get('method')} | "
                f"peak memory {d.get('memory', {}).get('peak_rss_mb')} MB |")
    if status != 200 or not d.get("ok"):
        return rows, problems + [f"health details failed ({status})"]
    if not data.get("digest_built_at"):
        problems.append("the live server has no case digest")
    if data.get("pipeline", {}).get("last_run_failed"):
        problems.append("the live server's last sync failed")
    return rows, problems


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--site", help="the GitHub Pages URL")
    p.add_argument("--api", help="the live server's URL")
    p.add_argument("--out", help="also write the report here")
    a = p.parse_args(argv)
    rows, problems = [], []
    for url, check in ((a.site, check_site), (a.api, check_api)):
        if url:
            r, pr = check(url)
            rows += r
            problems += pr
    head = "All good." if not problems else "Something is wrong:\n\n" + "\n".join(f"- {x}" for x in problems)
    report = "\n".join([f"### ClearCase demo health, {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC", "", head, "",
                        "| Check | Where | Result | Detail |", "|---|---|---|---|", *rows, ""])
    print(report)
    if a.out:
        with open(a.out, "w") as f:
            f.write(report)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
