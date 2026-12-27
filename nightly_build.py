#!/usr/bin/env python3
"""Build every data page on a machine that starts from a fresh clone.

r2_store.py pull has to put the trade files and the state next to this script
first. The steps run without any credentials.

  nightly_build.py freesis   # add the latest FreeSIS statistics
  nightly_build.py build     # run the page builders
  nightly_build.py check     # compare the result with the live site

A failed required builder stops the build. An optional one depends on a
service that can be down (stock prices, FreeSIS); its files are then taken from
the live site, so the page stays as it is there.

check fails when the built site lost trading days or many issuers that the
live site has. A deployment replaces the whole site, so that would delete
published history.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from fetch_trades import SITE, http_get
from r2_store import KST

HERE = Path(__file__).resolve().parent
PAGES = HERE / "github_pages"
FREESIS_START = "20251024"  # first day of the insurance page
FREESIS_TABLES = {"trade": "trade_status", "investor": "investor_otc",
                  "yields": "final_yields"}
OVERLAP_DAYS = 7  # fetched again, so a day that failed is filled in later
STALE_DAYS = 14  # longer than any holiday, so nothing newer means a failure
MIN_ISSUER_SHARE = 0.9

# Text that only the right file has, for the files taken from the live site.
LIVE_MARKS = {
    "divergence_data.js": b"window.DIVERGENCE =",
    "market_data.js": b"window.MARKET =",
    "insurance/index.html": b"sdykim-bond-credit-monitor/insurance'",
}
# Inputs of the builders and a page that is not on the live site.
NOT_DEPLOYED = ("monthly", "intraday", "nav_fragment.html")

# (command, files to take from the live site when it fails; None = required)
STEPS = [
    (["build_dashboard.py"], None),
    (["build_issuers.py"], None),
    (["build_bonds.py"], None),
    (["track_ratings.py"], None),
    (["build_html.py", "--github"], None),
    (["build_structure.py"], None),
    (["build_events.py"], None),
    (["build_trends.py"], None),
    (["build_divergence.py"], ["divergence_data.js"]),
    (["build_insurance.py"], ["insurance/index.html"]),
    (["check_alerts.py"], []),
]


def run(cmd):
    print("==", " ".join(cmd), flush=True)
    start = time.monotonic()
    code = subprocess.run([sys.executable, *cmd], cwd=HERE).returncode
    print(f"== exit {code} after {time.monotonic() - start:.0f}s", flush=True)
    return code


def freesis_answers():
    """One small request. From GitHub's servers FreeSIS times out or answers
    with something else than data, and the full fetch takes minutes to fail."""
    body = {"dmSearch": {"tmpV40": "1000000", "tmpV41": "1", "tmpV1": "D",
                         "tmpV45": FREESIS_START, "tmpV46": "",
                         "OBJ_NM": "STATBND0100000010BO"}}
    req = urllib.request.Request(
        "https://freesis.kofia.or.kr/meta/getMetaDataList.do",
        data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json; charset=utf-8",
                 "User-Agent": "Mozilla/5.0", "X-Requested-With": "XMLHttpRequest"})
    for _ in range(2):
        try:
            with urllib.request.urlopen(req, timeout=20) as res:
                return bool(json.loads(res.read()).get("ds1"))
        except Exception as err:
            print(f"FreeSIS: {type(err).__name__}")
    return False


def freesis():
    """Fetch each table from its own last day on. A table that is not there
    yet starts at FREESIS_START. All of it can be downloaded again."""
    import pandas as pd

    def last_day(path):
        return str(pd.read_parquet(path, columns=["date"])["date"].max())

    if not freesis_answers():
        print("FreeSIS does not answer with data", file=sys.stderr)
        return 1
    base = HERE / "freesis"
    (base / "data").mkdir(exist_ok=True)
    (base / "raw").mkdir(exist_ok=True)
    end = (datetime.now(KST) - timedelta(days=1)).strftime("%Y%m%d")
    stale = (datetime.now(KST) - timedelta(days=STALE_DAYS)).strftime("%Y%m%d")
    code = 0
    for only, table in FREESIS_TABLES.items():
        path = base / "data" / (table + ".parquet")
        start = FREESIS_START
        if path.exists():
            start = (datetime.strptime(last_day(path), "%Y%m%d")
                     - timedelta(days=OVERLAP_DAYS)).strftime("%Y%m%d")
        failed = run(["freesis/fetch_freesis.py", "--start", start, "--end", end,
                      "--only", only])
        if not path.exists():
            # The site does not answer. The other tables take one call a day,
            # each with retries, so do not even start.
            return 1
        if failed or last_day(path) < stale:
            code = 1
    return code


def last_day(page):
    found = re.search(rb'"last": ?"([0-9-]+)"', page)
    return found.group(1) if found else b""


def from_live_site(rel):
    # The site redirects .../index.html to a path outside its own folder, and
    # answers an unknown path with the main page instead of an error.
    data = http_get(f"{SITE}/{rel.removesuffix('index.html')}", timeout=60)
    if LIVE_MARKS[rel] not in data:
        raise RuntimeError(f"the live site has no {rel}")
    path = PAGES / rel
    # The page in the repository has the current menu. Keep it unless the live
    # one has newer data.
    if path.exists() and b"" < last_day(data) <= last_day(path.read_bytes()):
        print(f"kept the repository version of {rel}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    print(f"kept the live version of {rel}")


def build():
    # Written by build_trends.py only when it has FreeSIS data.
    (PAGES / "market_data.js").unlink(missing_ok=True)
    for cmd, fallback in STEPS:
        if run(cmd) == 0:
            continue
        if fallback is None:
            print(f"{cmd[0]} failed, nothing will be deployed", file=sys.stderr)
            return 1
        for rel in fallback:
            from_live_site(rel)
    if not (PAGES / "market_data.js").exists():
        from_live_site("market_data.js")
    for name in NOT_DEPLOYED:
        path = PAGES / name
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    return 0


def problems(new, live, last_monitor, live_monitor):
    """What the built site would take away from the live one."""
    out = []
    lost = sorted(set(live["dates"]) - set(new["dates"]))
    if lost:
        out.append(f"{len(lost)} trading days are missing: {' '.join(lost)}")
    if len(new["issuers"]) < MIN_ISSUER_SHARE * len(live["issuers"]):
        out.append(f"issuers fell from {len(live['issuers'])} to {len(new['issuers'])}")
    if last_monitor < live_monitor:
        out.append(f"the monitor page ends on {last_monitor}, the live one on {live_monitor}")
    return out


def monitor_last(text):
    return re.search(r'"last_date": *"(\d{8})"', text).group(1)


def check():
    new = json.loads((PAGES / "analysis-index.json").read_text(encoding="utf-8"))
    live = json.loads(http_get(SITE + "/analysis-index.json", timeout=60))
    found = problems(
        new, live,
        monitor_last((PAGES / "monitor" / "data.js").read_text(encoding="utf-8")),
        monitor_last(http_get(SITE + "/monitor/data.js", timeout=60).decode("utf-8")))
    print(f"built: {len(new['dates'])} days to {max(new['dates'])}, "
          f"live: {len(live['dates'])} days to {max(live['dates'])}")
    for line in found:
        print("STOP:", line, file=sys.stderr)
    return 1 if found else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("step", choices=["freesis", "build", "check"])
    return {"freesis": freesis, "build": build, "check": check}[
        ap.parse_args(argv).step]()


if __name__ == "__main__":
    sys.exit(main())
