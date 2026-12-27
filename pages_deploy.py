#!/usr/bin/env python3
"""Deploy the static site and the Pages worker to a Cloudflare Pages project
through the direct upload API.

It needs only a Cloudflare API token. It does not depend on any agent
platform, connector or machine-specific path.

Environment:
  CLOUDFLARE_API_TOKEN    required. Token with "Cloudflare Pages: Edit" on the account.
  CLOUDFLARE_ACCOUNT_ID   required.
  CF_PAGES_PROJECT        optional, default "bond-credit-monitor".
  CLOUDFLARE_API_BASE     optional, default https://api.cloudflare.com/client/v4
                          (only for testing against a local stand-in).

Usage:
  pages_deploy.py --from-repo --dry-run   # show what would be sent, call nothing
  pages_deploy.py --from-repo             # deploy
  pages_deploy.py --from-repo --preview   # deploy to a separate address only
  pages_deploy.py --bundle DIR            # deploy a prepared directory instead

--preview leaves the live site alone. It sends the pages without the worker, so
nothing there can read or write event requests, and under the path of the live
site, so the links between the pages work.

Bundle layout (both modes build the same thing):
  assets   every file under the site root except the special top-level files
           _worker.js, _headers, _redirects, _routes.json and functions/
  worker   _worker.js, sent as the advanced-mode worker bundle part

--from-repo takes github_pages/ as the site root and request-api/_worker.js as
the worker. Run it on the machine that builds the pages: a fresh clone lacks
data files that are built but not committed (market_data.js, intraday-data/ and
others), and a deployment replaces the whole site. Both modes stop when a file
that a page loads is missing. That layout is an assumption: the earlier bundle
was built outside this repository, so compare the --dry-run listing with the
live site first.

Needs the blake3 package (pip install blake3), used to hash assets the way
wrangler does.
"""
import argparse
import base64
import json
import mimetypes
import os
import posixpath
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKIP_TOP = {"_worker.js", "_headers", "_redirects", "_routes.json"}
DEFAULT_BASE = "https://api.cloudflare.com/client/v4"
SITE_PREFIX = "/bond-credit-monitor/"
# Loaded by page code under names built at run time, so the HTML does not name
# them. One entry ending in "/" stands for at least one file below it.
FETCHED = ("/analysis-index.json", "/analysis-issuers/", "/events-data/", "/intraday-data/")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused")


def open_req(req, timeout=300):
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class Cloudflare:
    """Account calls use the API token. Asset calls use the short-lived
    upload JWT that the API returns, as the API intends."""

    def __init__(self, token, account_id, project, base=DEFAULT_BASE):
        self.token, self.account_id = token, account_id
        self.project, self.base = project, base.rstrip("/")

    def _call(self, method, path, bearer, data=None, content_type=None):
        req = urllib.request.Request(self.base + path, method=method, data=data)
        req.add_header("Authorization", f"Bearer {bearer}")
        if content_type:
            req.add_header("Content-Type", content_type)
        return open_req(req)

    def account(self, method, path, data=None, content_type=None):
        return self._call(method, path, self.token, data, content_type)

    def jwt(self, method, path, jwt, data=None, content_type=None):
        return self._call(method, path, jwt, data, content_type)

    def project_path(self, suffix=""):
        return f"/accounts/{self.account_id}/pages/projects/{self.project}{suffix}"


def multipart(fields):
    """fields: list of (name, value_bytes, content_type or None[, filename])."""
    boundary = "----cfpages" + uuid.uuid4().hex
    out = []
    for field in fields:
        name, value, ctype = field[0], field[1], field[2]
        filename = field[3] if len(field) > 3 else None
        out.append(f"--{boundary}\r\n".encode())
        disp = f'Content-Disposition: form-data; name="{name}"'
        if filename:
            disp += f'; filename="{filename}"'
        out.append((disp + "\r\n").encode())
        if ctype:
            out.append(f"Content-Type: {ctype}\r\n".encode())
        out.append(b"\r\n")
        out.append(value)
        out.append(b"\r\n")
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


def file_hash(data: bytes, rel: str) -> str:
    # Mirrors wrangler hashFile: blake3 of the base64 text plus the
    # extension without a dot, first 32 hex characters.
    from blake3 import blake3
    name = rel.rsplit("/", 1)[-1]
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    if ext == name:
        ext = ""
    digest = blake3(base64.b64encode(data) + ext.encode()).hexdigest()
    return digest[:32]


def collect(site_root: Path, worker_path):
    """Return ({'/rel/path': Path}, worker bytes or None)."""
    files = {}
    for path in sorted(site_root.rglob("*")):
        if not path.is_file():
            continue
        rel = "/" + path.relative_to(site_root).as_posix()
        top = rel.split("/")[1]
        if top in SKIP_TOP or top == "functions":
            continue
        files[rel] = path
    worker_js = None
    if worker_path is not None and Path(worker_path).is_file():
        worker_js = Path(worker_path).read_bytes()
    return files, worker_js


def missing_files(files):
    """Files that the pages load but the site root does not hold."""
    missing = {}
    for rel, path in files.items():
        if posixpath.basename(rel) != "index.html":
            continue
        for src in re.findall(r'<script[^>]*\ssrc="([^"]+)"', path.read_text(encoding="utf-8")):
            if re.match(r"([a-z]+:)?//", src, re.I):
                continue
            src = src.split("?")[0]
            if src.startswith(SITE_PREFIX):
                src = "/" + src[len(SITE_PREFIX):]
            target = posixpath.normpath(posixpath.join(posixpath.dirname(rel), src))
            if target not in files:
                missing.setdefault(target, rel)
    for name in FETCHED:
        found = any(f.startswith(name) for f in files) if name.endswith("/") else name in files
        if not found:
            missing.setdefault(name, "/index.html")
    return missing


def deploy(cf, files, worker_js, branch="main"):
    manifest, blobs = {}, {}
    for rel, path in files.items():
        data = path.read_bytes()
        h = file_hash(data, rel)
        manifest[rel] = h
        blobs[h] = (rel, data)
    print(f"files={len(files)} unique_blobs={len(blobs)}")

    status, body = cf.account("GET", cf.project_path("/upload-token"))
    payload = json.loads(body)
    if status != 200 or not payload.get("success"):
        print("upload-token failed:", status, body[:300])
        return 1
    jwt = payload["result"]["jwt"]
    print("upload token acquired")

    status, body = cf.jwt(
        "POST", "/pages/assets/check-missing", jwt,
        data=json.dumps({"hashes": list(blobs)}).encode(),
        content_type="application/json")
    payload = json.loads(body)
    if status != 200 or not payload.get("success"):
        print("check-missing failed:", status, body[:300])
        return 1
    result = payload["result"]
    missing = result["missing"] if isinstance(result, dict) else result
    print(f"missing={len(missing)}")

    batch, batch_bytes, batches = [], 0, []
    for h in missing:
        rel, data = blobs[h]
        batch.append((h, rel, data))
        batch_bytes += len(data)
        if len(batch) >= 100 or batch_bytes >= 8_000_000:
            batches.append(batch)
            batch, batch_bytes = [], 0
    if batch:
        batches.append(batch)
    for i, batch in enumerate(batches, 1):
        entries = []
        for h, rel, data in batch:
            ctype = mimetypes.guess_type(rel)[0] or "application/octet-stream"
            entries.append({
                "key": h,
                "value": base64.b64encode(data).decode(),
                "metadata": {"contentType": ctype},
                "base64": True,
            })
        status, body = cf.jwt(
            "POST", "/pages/assets/upload", jwt,
            data=json.dumps(entries).encode(),
            content_type="application/json")
        payload = json.loads(body) if body else {}
        if status != 200 or not payload.get("success"):
            print(f"upload batch {i} failed:", status, body[:300])
            return 1
        print(f"uploaded batch {i}/{len(batches)} ({len(batch)} files)")

    status, body = cf.jwt(
        "POST", "/pages/assets/upsert-hashes", jwt,
        data=json.dumps({"hashes": list(blobs)}).encode(),
        content_type="application/json")
    print("upsert-hashes:", status)

    fields = [("manifest", json.dumps(manifest).encode(), None),
              ("branch", branch.encode(), None)]
    if worker_js is not None:
        inner, inner_ctype = multipart([
            ("metadata",
             json.dumps({"main_module": "_worker.js"}).encode(),
             "application/json"),
            ("_worker.js", worker_js, "application/javascript+module",
             "_worker.js"),
        ])
        fields.append(("_worker.bundle", inner, inner_ctype, "_worker.bundle"))
        print("worker bundle attached:", len(worker_js), "bytes")
    body_bytes, ctype_header = multipart(fields)
    status, body = cf.account(
        "POST", cf.project_path("/deployments"),
        data=body_bytes, content_type=ctype_header)
    payload = json.loads(body) if body else {}
    if status != 200 or not payload.get("success"):
        print("create deployment failed:", status, body[:500])
        return 1
    dep = payload["result"]
    dep_id = dep["id"]
    print("deployment created:", dep_id, dep.get("url"))

    for _ in range(60):
        time.sleep(5)
        status, body = cf.account("GET", cf.project_path(f"/deployments/{dep_id}"))
        payload = json.loads(body)
        stage = (payload.get("result") or {}).get("latest_stage") or {}
        print("stage:", stage.get("name"), stage.get("status"))
        if stage.get("status") == "success":
            print("DEPLOYMENT SUCCESS", dep.get("url"))
            return 0
        if stage.get("status") == "failure":
            print("DEPLOYMENT FAILED")
            return 1
    print("deployment still running after polling window")
    return 2


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--from-repo", action="store_true",
                     help="site root github_pages/, worker request-api/_worker.js")
    src.add_argument("--bundle", metavar="DIR",
                     help="a prepared directory with the worker at DIR/_worker.js")
    ap.add_argument("--dry-run", action="store_true",
                    help="list what would be sent; no network call, no credentials needed")
    ap.add_argument("--preview", action="store_true",
                    help="deploy the pages to a preview address, without the worker")
    args = ap.parse_args(argv)

    if args.from_repo:
        site_root = HERE / "github_pages"
        worker_path = HERE / "request-api" / "_worker.js"
    else:
        site_root = Path(args.bundle)
        worker_path = site_root / "_worker.js"
    if not site_root.is_dir():
        print(f"site root not found: {site_root}", file=sys.stderr)
        return 2
    files, worker_js = collect(site_root, worker_path)
    if not files:
        print(f"no files under {site_root}", file=sys.stderr)
        return 2

    if args.dry_run:
        total = sum(p.stat().st_size for p in files.values())
        print(f"site root: {site_root}")
        print(f"assets: {len(files)} files, {total} bytes")
        for rel in files:
            print("  " + rel)
        print("worker:", f"{worker_path} ({len(worker_js)} bytes)"
              if worker_js is not None else "none (the deployment would have no /api routes)")
    missing = missing_files(files)
    for name, page in sorted(missing.items()):
        print(f"missing: {name} (loaded by {page})", file=sys.stderr)
    if missing:
        print("a deployment replaces the whole site, so the files above would "
              "disappear from it; build the pages first", file=sys.stderr)
        return 2
    if args.dry_run:
        return 0

    token = os.environ.get("CLOUDFLARE_API_TOKEN", "")
    account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
    if not token or not account_id:
        print("set CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID", file=sys.stderr)
        return 2
    if worker_js is None:
        print(f"no worker at {worker_path}; deploying without it would remove "
              "the /api routes, so this stops", file=sys.stderr)
        return 2
    cf = Cloudflare(token, account_id,
                    os.environ.get("CF_PAGES_PROJECT", "bond-credit-monitor"),
                    os.environ.get("CLOUDFLARE_API_BASE", DEFAULT_BASE))
    if args.preview:
        code = deploy(cf, {SITE_PREFIX.rstrip("/") + rel: path for rel, path in files.items()},
                      None, branch="preview")
        print(f"the pages are under {SITE_PREFIX} of the address above")
        return code
    return deploy(cf, files, worker_js)


if __name__ == "__main__":
    sys.exit(main())
