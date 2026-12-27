#!/usr/bin/env python3
"""Copy new files from the collector's file server into the R2 bucket.

The bucket version of download.sh, for a machine that keeps nothing between
runs. What the bucket holds decides what is new, and every file is stored as
soon as it is converted, so a run that stops half way carries on next time.

  fetch_trades.py --report             # compare server, bucket and live site
  fetch_trades.py [--max-minutes 300]  # fetch what is new

The manners of download.sh stay: one file at a time, 3 seconds apart, and a
stop after 5 failures in a row. A missing file answers 500, not 404.

Exit code 3: the server could not be reached. With GITHUB_OUTPUT set, writes
backlog=N, the number of listed trade files that this run did not get to. A run
that breaks down writes none, and then nothing must be built.
"""
import argparse
import html
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from r2_store import ISSUE_RE, KST, TRADE_RE, Conflict, Store, raw_key

SERVER = os.environ.get("TRADE_SERVER") or "http://35.227.144.191:8000"
SITE = os.environ.get("SITE_URL") or "https://sdykim.me/bond-credit-monitor"
UA = "Mozilla/5.0 (bond-credit-monitor nightly build)"
GAP_SECONDS = 3
MAX_FAILURES = 5
MD5_KEY = "state/converted_md5.txt"


def http_get(url, timeout=180, tries=3, wait=10):
    """Body of a URL. A transfer that is cut short raises, because
    http.client checks it against Content-Length."""
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as res:
                return res.read()
        except urllib.error.HTTPError:
            raise
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(wait)


def server_files():
    """{stored name: name on the server}. The names come from outside, so only
    the two known patterns get through."""
    page = http_get(SERVER + "/", timeout=60).decode("utf-8", "replace")
    out = {}
    for href in re.findall(r'href="/download/([^"]+)"', page):
        name = urllib.parse.unquote(html.unescape(href))
        stored = name if name.endswith(".parquet") else name + ".parquet"
        if raw_key(stored):
            out[stored] = name
    if not out:
        raise RuntimeError("the index lists no data files")
    return out


def to_parquet(data, name):
    """Parquet bytes of a downloaded file, all columns as text, as
    download.sh writes them."""
    import pandas as pd

    if name.endswith(".parquet"):
        pd.read_parquet(io.BytesIO(data))  # raises when it is not readable
        return data
    if data[:2] == b"PK":
        df = pd.read_excel(io.BytesIO(data), engine="openpyxl", dtype=str,
                           keep_default_na=False)
    else:  # some .xlsx files are CSV inside
        df = pd.read_csv(io.BytesIO(data), encoding="utf-8", dtype=str,
                         keep_default_na=False)
    if not len(df):
        raise ValueError("no rows")
    out = io.BytesIO()
    df.to_parquet(out, compression="snappy", index=False)
    if pd.read_parquet(io.BytesIO(out.getvalue())).shape != df.shape:
        raise ValueError("shape changed in conversion")
    return out.getvalue()


class Md5Record:
    """converted_md5.txt: "md5" lines from download.sh, "md5 name" lines from
    here. The server sometimes repeats a day's file under another date. Such a
    copy is not stored, and its name is kept so it is not fetched again."""

    def __init__(self, store):
        self.store = store
        self.lines = (store.get(MD5_KEY) or b"").decode().split("\n")
        self.lines = [s for s in self.lines if s.strip()]
        self.md5s = {s.split()[0] for s in self.lines}
        self.names = {s.split()[1] for s in self.lines if len(s.split()) > 1}

    def add(self, md5, name):
        self.lines.append(f"{md5} {name}")
        self.md5s.add(md5)
        self.names.add(name)
        self.store.put(MD5_KEY, ("\n".join(self.lines) + "\n").encode(), overwrite=True)


def fetch_order(names):
    """The newest issue file first, since the build needs one, then the trade
    files from old to new, then the other issue files."""
    trades = sorted(n for n in names if TRADE_RE.fullmatch(n))
    issues = sorted((n for n in names if ISSUE_RE.fullmatch(n)), reverse=True)
    return issues[:1] + trades + issues[1:]


def fetch(store, max_minutes):
    import hashlib

    try:
        listed = server_files()
    except Exception as err:
        print(f"file server: {type(err).__name__}", file=sys.stderr)
        return 3, 0
    stored = {k.rsplit("/", 1)[1] for k in
              [*store.list("raw/trades/"), *store.list("raw/issues/")]}
    record = Md5Record(store)
    todo = fetch_order(set(listed) - stored - record.names)
    print(f"server lists {len(listed)} files, {len(todo)} are new")
    end = time.monotonic() + max_minutes * 60
    done = failed = failures = tried = 0
    for i, name in enumerate(todo):
        if time.monotonic() > end:
            print("time is up, the rest is for the next run")
            break
        if i:
            time.sleep(GAP_SECONDS)
        tried += 1
        try:
            data = http_get(f"{SERVER}/download/{urllib.parse.quote(listed[name])}")
            failures = 0
        except Exception as err:
            failures += 1
            failed += 1
            print(f"FAIL download {name}: {getattr(err, 'code', type(err).__name__)}")
            if failures >= MAX_FAILURES:
                print("too many failures in a row, stopping")
                break
            continue
        md5 = hashlib.md5(data).hexdigest()
        if md5 in record.md5s:
            print(f"DUP {name}: same content as a stored file")
            record.add(md5, name)
            done += 1
            continue
        try:
            body = to_parquet(data, listed[name])
        except Exception as err:
            failed += 1
            print(f"FAIL convert {name}: {type(err).__name__}")
            continue
        try:
            store.put(raw_key(name), body, overwrite=False)
        except Conflict:
            failed += 1
            print(f"FAIL store {name}: the bucket has other content under it")
            continue
        record.add(md5, name)
        done += 1
        print(f"stored {name} ({len(body) / 1e6:.2f} MB)")
    # Only files that this run did not get to. One file that is broken on the
    # server must not hold every later build back.
    backlog = sum(1 for n in todo[tried:] if TRADE_RE.fullmatch(n))
    print(f"done: {done} handled, {failed} failed, "
          f"{len(todo) - tried} not tried ({backlog} trade files)")
    return 0, backlog


def site_dates():
    index = json.loads(http_get(SITE + "/analysis-index.json", timeout=60))
    return set(index["dates"])


def spans(dates):
    return f"{len(dates)} ({min(dates)}..{max(dates)})" if dates else "0"


def report(store):
    """Which trading days can be fetched, and which only an older copy has."""
    def days(names):
        return {m.group(1) for m in map(TRADE_RE.fullmatch, names) if m}

    code = 0
    server, live = set(), set()
    try:
        server = days(server_files())
        print("trade days on the file server:", spans(server))
    except Exception as err:
        print(f"file server not reachable: {type(err).__name__}")
        code = 3
    bucket = days(k.rsplit("/", 1)[1] for k in store.list("raw/trades/"))
    print("trade days in the bucket:     ", spans(bucket))
    try:
        live = site_dates()
        print("trade days on the live site:  ", spans(live))
    except Exception as err:
        print(f"live site not reachable: {type(err).__name__}")
        code = 3
    print("can be fetched:", len(server - bucket))
    lost = sorted(live - server - bucket)
    print("on the live site, but in neither the server nor the bucket:",
          len(lost), " ".join(lost))
    known = server | bucket
    if known:
        day = datetime.strptime(min(known), "%Y%m%d")
        last = datetime.now(KST).replace(tzinfo=None)
        gaps = []
        while day <= last:
            d = day.strftime("%Y%m%d")
            if day.weekday() < 5 and d not in known:
                gaps.append(d)
            day += timedelta(days=1)
        print("weekdays without a file, holidays included:", len(gaps), " ".join(gaps))
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--max-minutes", type=float, default=300)
    args = ap.parse_args(argv)
    store = Store.from_env()
    if args.report:
        return report(store)
    store.check_state_writable()
    code, backlog = fetch(store, args.max_minutes)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"backlog={backlog}\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
