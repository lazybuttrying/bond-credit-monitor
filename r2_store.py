#!/usr/bin/env python3
"""Trade data store on Cloudflare R2 (S3 API).

Layout of the private bucket:
  raw/trades/      result_today_YYYYMMDD.xlsx.parquet, never overwritten
  raw/issues/      kofia_bis_bond_issue_YYYYMMDD.csv.parquet, never overwritten
  raw/reference/   dart_financials.json and backtest/, never overwritten
  state/           what the next build carries on from: rating history, alert
                   cooldowns, the md5 record and the FreeSIS tables
  state-history/   YYYY-MM-DD/ copies of state/, the last 30 days. R2 has no
                   object versioning, so this is the way back from a bad write
  build/           the last deployed site and the computed JSON, can be rebuilt

The event request worker has a bucket of its own (binding REQUESTS). Do not
point this script at it.

Usage:
  r2_store.py upload DIR [--dry-run]   # first move, from an existing data folder
  r2_store.py status                   # what the bucket holds
  r2_store.py pull                     # raw and state files into this folder
  r2_store.py push-state               # after a build
  r2_store.py push-build               # after a deployment

Environment:
  CLOUDFLARE_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY   required
  R2_BUCKET      optional, default bond-credit-monitor-data
  R2_ENDPOINT    optional, only for testing against a local stand-in

Needs boto3.
"""
import argparse
import hashlib
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
DEFAULT_BUCKET = "bond-credit-monitor-data"
HISTORY_DAYS = 30

TRADE_RE = re.compile(r"result_today_(\d{8})\.xlsx\.parquet")
ISSUE_RE = re.compile(r"kofia_bis_bond_issue_(\d{8})\.csv\.parquet")
STATE_FILES = (".ratings_state.json", "rating_changes.json",
               ".credit_alerts_seen.json", "converted_md5.txt")
BUILD_FILES = ("issuers.json", "dashboard_data.json", "bonds.json")


class Conflict(Exception):
    """The key exists with other content and must not be overwritten."""


def raw_key(name):
    """Bucket key of a raw file name, or None when it is not one."""
    if TRADE_RE.fullmatch(name):
        return "raw/trades/" + name
    if ISSUE_RE.fullmatch(name):
        return "raw/issues/" + name
    return None


class Store:
    def __init__(self, client, bucket):
        self.client, self.bucket = client, bucket

    @classmethod
    def from_env(cls):
        import boto3
        from botocore.config import Config

        need = ["R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"]
        if not os.environ.get("R2_ENDPOINT"):
            need.append("CLOUDFLARE_ACCOUNT_ID")
        missing = [n for n in need if not os.environ.get(n)]
        if missing:
            sys.exit("set " + ", ".join(missing))
        endpoint = os.environ.get("R2_ENDPOINT") or (
            f"https://{os.environ['CLOUDFLARE_ACCOUNT_ID']}.r2.cloudflarestorage.com")
        client = boto3.client(
            "s3", endpoint_url=endpoint, region_name="auto",
            aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
            aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
            config=Config(
                retries={"max_attempts": 5, "mode": "standard"},
                max_pool_connections=16,
                # R2 does not implement the full-object checksums that
                # newer boto3 versions add by default.
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required"))
        return cls(client, os.environ.get("R2_BUCKET") or DEFAULT_BUCKET)

    def list(self, prefix):
        """{key: (size, md5)} below a prefix. Every object is written with a
        single PUT, so its ETag is the md5 of its content."""
        out = {}
        pages = self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=prefix)
        for page in pages:
            for o in page.get("Contents", []):
                out[o["Key"]] = (o["Size"], o["ETag"].strip('"'))
        return out

    def get(self, key):
        """Content of an object, or None when there is none."""
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except self.client.exceptions.NoSuchKey:
            return None

    def put(self, key, data, overwrite):
        """Write one object and check what arrived. Without overwrite an
        existing object stays: True when written, False when the same content
        is there already, Conflict when other content is."""
        from botocore.exceptions import ClientError

        md5 = hashlib.md5(data).hexdigest()
        extra = {} if overwrite else {"IfNoneMatch": "*"}
        try:
            etag = self.client.put_object(
                Bucket=self.bucket, Key=key, Body=data, **extra)["ETag"].strip('"')
        except ClientError as err:
            code = err.response.get("Error", {}).get("Code")
            # A bucket lock on raw/ answers before the condition does.
            if overwrite or code not in ("PreconditionFailed", "412",
                                         "ObjectLockedByBucketPolicy"):
                raise
            if self.list(key).get(key, (0, ""))[1] == md5:
                return False
            raise Conflict(key) from None
        if etag != md5:
            raise RuntimeError(f"{key}: content changed on the way to the bucket")
        return True

    def check_state_writable(self):
        """Stop with a plain message when a bucket lock covers more than raw/.
        Such a lock lets the first write of a key through and refuses the
        next, so state/ could never be updated."""
        from botocore.exceptions import ClientError

        try:
            for _ in range(2):
                self.put("state/.write-check", b"ok", overwrite=True)
        except ClientError as err:
            if err.response.get("Error", {}).get("Code") != "ObjectLockedByBucketPolicy":
                raise
            sys.exit("A bucket lock rule covers state/. In the bucket's settings, "
                     "limit the rule to the prefix raw/ and run this again.")

    def download(self, key, path):
        data = self.get(key)
        if data is None:
            raise FileNotFoundError(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        part.write_bytes(data)
        part.replace(path)


def local_files(root):
    """[(key, path)] of everything in a data folder that belongs in the
    bucket: the raw files first, so that state never runs ahead of them."""
    raw, state = [], []
    for p in sorted(root.iterdir()):
        if p.is_file() and p.stat().st_size and raw_key(p.name):
            raw.append((raw_key(p.name), p))
    if (root / "dart_financials.json").is_file():
        raw.append(("raw/reference/dart_financials.json", root / "dart_financials.json"))
    for p in sorted((root / "backtest").rglob("*")):
        rel = p.relative_to(root)
        if p.is_file() and not any(s.startswith((".", "__")) for s in rel.parts):
            raw.append(("raw/reference/" + rel.as_posix(), p))
    for p in sorted((root / "freesis" / "data").glob("*.parquet")):
        state.append(("state/freesis/" + p.name, p))
    for name in STATE_FILES:
        if (root / name).is_file():
            state.append(("state/" + name, root / name))
    return raw + state


def upload(store, root, dry_run):
    files = local_files(root)
    if not files:
        print(f"no data files in {root}", file=sys.stderr)
        return 2
    have = {} if store is None else {**store.list("raw/"), **store.list("state/")}
    written = same = 0
    conflicts = []
    for key, path in files:
        data = path.read_bytes()
        if key in have:
            if have[key][1] == hashlib.md5(data).hexdigest():
                same += 1
            else:
                conflicts.append(key)
            continue
        if not dry_run:
            store.put(key, data, overwrite=False)
        written += 1
    for prefix in ("raw/trades/", "raw/issues/", "raw/reference/", "state/"):
        group = [p for k, p in files if k.startswith(prefix)]
        print(f"{prefix}: {len(group)} files, "
              f"{sum(p.stat().st_size for p in group) / 1e6:.1f} MB")
    print(f"{'would write' if dry_run else 'written'}: {written}, already there: {same}")
    for key in conflicts:
        print(f"differs from the bucket, left alone: {key}", file=sys.stderr)
    return 1 if conflicts else 0


def pull(store, root):
    """Every trade file, the newest issue file (the build reads only that
    one) and the state files."""
    trades = store.list("raw/trades/")
    issues = sorted(store.list("raw/issues/"))
    jobs = [(k, root / k.rsplit("/", 1)[1]) for k in trades]
    jobs += [(k, root / k.rsplit("/", 1)[1]) for k in issues[-1:]]
    for key in store.list("state/"):
        rel = key[len("state/"):]
        if rel.startswith("freesis/"):
            jobs.append((key, root / "freesis" / "data" / rel[len("freesis/"):]))
        elif rel in STATE_FILES:
            jobs.append((key, root / rel))
    with ThreadPoolExecutor(12) as pool:
        list(pool.map(lambda j: store.download(*j), jobs))
    print(f"pulled {len(trades)} trade files, {len(issues[-1:])} issue file, "
          f"{len(jobs) - len(trades) - len(issues[-1:])} state files")
    return 0


def push_state(store, root, today=None):
    today = today or datetime.now(KST).date()
    files = [(k, p) for k, p in local_files(root) if k.startswith("state/")]
    for key, path in files:
        data = path.read_bytes()
        store.put(f"state-history/{today.isoformat()}/{key[len('state/'):]}",
                  data, overwrite=True)
        store.put(key, data, overwrite=True)
    cutoff = (today - timedelta(days=HISTORY_DAYS)).isoformat()
    old = [k for k in store.list("state-history/") if k.split("/")[1] < cutoff]
    for key in old:
        store.client.delete_object(Bucket=store.bucket, Key=key)
    print(f"saved {len(files)} state files, dropped {len(old)} old copies")
    return 0


def push_build(store, root):
    """Mirror the deployed site and the computed JSON into build/."""
    site = root / "github_pages"
    files = {"build/site/" + p.relative_to(site).as_posix(): p
             for p in site.rglob("*") if p.is_file()}
    files.update({"build/" + n: root / n for n in BUILD_FILES if (root / n).is_file()})
    have = store.list("build/")

    def one(item):
        key, path = item
        data = path.read_bytes()
        if have.get(key, (0, ""))[1] == hashlib.md5(data).hexdigest():
            return 0
        store.put(key, data, overwrite=True)
        return 1

    with ThreadPoolExecutor(12) as pool:
        written = sum(pool.map(one, files.items()))
    gone = [k for k in have if k not in files]
    for key in gone:
        store.client.delete_object(Bucket=store.bucket, Key=key)
    print(f"build/: {len(files)} files, {written} written, {len(gone)} removed")
    return 0


def status(store):
    for prefix, rx in (("raw/trades/", TRADE_RE), ("raw/issues/", ISSUE_RE),
                       ("raw/reference/", None), ("state/", None),
                       ("state-history/", None), ("build/", None)):
        objs = store.list(prefix)
        line = f"{prefix}: {len(objs)} files, {sum(s for s, _ in objs.values()) / 1e6:.1f} MB"
        if rx and objs:
            dates = sorted(rx.fullmatch(k[len(prefix):]).group(1) for k in objs)
            line += f", {dates[0]}..{dates[-1]}"
        print(line)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    up = sub.add_parser("upload", help="first move, from an existing data folder")
    up.add_argument("dir", type=Path)
    up.add_argument("--dry-run", action="store_true",
                    help="list what would be sent; without credentials nothing is compared")
    for name in ("status", "pull", "push-state", "push-build"):
        sub.add_parser(name)
    args = ap.parse_args(argv)

    if args.cmd == "upload":
        if not args.dir.is_dir():
            sys.exit(f"no such folder: {args.dir}")
        offline = args.dry_run and not os.environ.get("R2_ACCESS_KEY_ID")
        return upload(None if offline else Store.from_env(), args.dir, args.dry_run)
    store = Store.from_env()
    if args.cmd == "status":
        return status(store)
    if args.cmd == "pull":
        return pull(store, HERE)
    if args.cmd == "push-state":
        return push_state(store, HERE)
    return push_build(store, HERE)


if __name__ == "__main__":
    sys.exit(main())
