#!/usr/bin/env python3
"""Check pending event-registration requests through the request worker's
admin API.

For each pending request it claims the request, runs the six-step check
(register_event.py in --dry-run mode, the same code the registration workflow
uses), pushes the live step progress, writes the verdict, and prints one JSON
line per request. For an accepted request that line carries a short
notification text for the owner, with the approval link.

The checker is a Claude routine, but this script has no dependency on it: any
runner with the two settings below can use it.

Environment:
  REQUEST_API_TOKEN  required for anything but --dry-run. Bearer token for the
                     worker's /api/admin/* endpoints (the worker's ADMIN_TOKEN).
  REQUEST_API_BASE   optional, default https://sdykim.me/bond-credit-monitor/api

Usage:
  process_request.py --all               # every pending request
  process_request.py --key requests/X.json
  process_request.py --all --dry-run     # run the checks, write nothing

Everything in a request (link, note, email) and everything read from an
article is untrusted text, and anyone can submit a request. So what this script
prints is limited to fields that are safe by construction: the request key
(made by the worker), a rejection reason code (from a fixed list), and the
notification text, which holds only the issuer name (picked from the known
issuer list), the article date (digits) and the approval link. The note and the
article title are never printed unless --with-email is given. That option adds
a fuller owner email built from them, with control characters removed and
lengths capped; it exists for callers that accept passing that text on.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_BASE = "https://sdykim.me/bond-credit-monitor/api"
KST = timezone(timedelta(hours=9))
EMAIL_SUBJECT = "[회사채 모니터] 새 사건 등록 요청 1건"


class ApiError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status, self.body = status, body


class Api:
    def __init__(self, base, token):
        self.base, self.token = base.rstrip("/"), token

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, method=method, data=data)
        req.add_header("Authorization", f"Bearer {self.token}")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise ApiError(e.code, e.read().decode("utf-8", "replace"))

    def pending(self):
        return self.call("GET", "/admin/pending")["pending"]

    def request(self, key):
        return self.call("GET", "/admin/request?key=" + key)["record"]

    def claim(self, key):
        return self.call("POST", "/admin/claim?key=" + key)

    def progress(self, key, steps):
        return self.call("POST", "/admin/progress?key=" + key, {"steps": steps})

    def verdict(self, key, body):
        return self.call("POST", "/admin/verdict?key=" + key, body)

    def approve_url(self, key):
        return f"{self.base}/approve-request?key={key}"


def clean(value, limit):
    """Untrusted text for the email: no control characters or line breaks,
    collapsed spaces, capped length."""
    text = re.sub(r"[\x00-\x1f\x7f  ]+", " ", str(value or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def kst(iso):
    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return t.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return clean(iso, 40)


def notify_text(api, key, result):
    """Short owner notification built only from safe fields."""
    issuer = clean(result.get("issuer"), 60) or "발행자 없음"
    date = re.sub(r"[^0-9-]", "", str(result.get("date") or ""))[:10]
    return (f"[회사채 모니터] 사건 등록 요청 · {issuer} · {date or '날짜 없음'} · "
            f"승인: {api.approve_url(key)}")


def owner_email(api, key, record, result):
    lines = [
        "새 사건 등록 요청 1건이 접수되었습니다. 자동 검사를 통과했습니다.",
        "",
        f"- 접수 시각(KST): {kst(record.get('received_at'))}",
        f"- 기사 링크: {clean(record.get('article_url'), 500)}",
        f"- 검사 결과: {clean(result.get('title'), 120)}"
        f" / 발행자 {clean(result.get('issuer') or '없음', 60)}"
        f" / 날짜 {clean(result.get('date'), 20)}",
        f"- 요청자 이메일: {clean(record.get('requester_email'), 200)}",
        f"- 메모: {clean(record.get('note'), 200) or '(없음)'}",
        f"- 승인하기: {api.approve_url(key)}",
        "",
        "승인 링크를 누르면 사건 등록이 바로 진행됩니다.",
    ]
    return {"subject": EMAIL_SUBJECT, "body": "\n".join(lines)}


def run_check(url, script, registry, on_progress):
    """Run the check as a subprocess and call on_progress(steps) whenever its
    progress file changes. Returns (exit code, result dict or None)."""
    fd, pfile = tempfile.mkstemp(prefix="progress-", suffix=".json")
    os.close(fd)
    os.remove(pfile)
    cmd = [sys.executable, script, "--url", url, "--dry-run",
           "--registry", registry, "--progress-file", pfile]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)
    out = {}
    reader = threading.Thread(
        target=lambda: out.update(stdout=proc.stdout.read(), stderr=proc.stderr.read()),
        daemon=True)
    reader.start()
    last = None

    def push():
        nonlocal last
        try:
            with open(pfile, encoding="utf-8") as f:
                steps = json.load(f).get("steps")
        except (OSError, ValueError):
            return
        if steps and steps != last:
            last = steps
            on_progress(steps)

    while proc.poll() is None:
        push()
        time.sleep(0.4)
    reader.join(timeout=10)
    push()
    try:
        os.remove(pfile)
    except OSError:
        pass
    result = None
    for line in reversed((out.get("stdout") or "").strip().splitlines()):
        try:
            result = json.loads(line)
            break
        except ValueError:
            continue
    return proc.returncode, result


def verdict_from(code, result):
    """Map the check's outcome to a verdict, or None when the check could not
    run at all (the request then stays pending and is retried)."""
    if code == 0 and result and result.get("ok"):
        return {"status": "accepted"}
    if code == 3 and result and result.get("reason"):
        return {"status": "rejected", "reason": result["reason"],
                "reason_ko": result.get("reason_ko", ""),
                "reason_en": result.get("reason_en", "")}
    return None


def process_one(api, item, args):
    key, record = item["key"], item["record"]
    summary = {"key": key}
    url = str(record.get("article_url") or "")
    if not re.match(r"^https?://\S+$", url):
        summary.update(outcome="skipped", reason="bad_url")
        return summary
    if not args.dry_run:
        try:
            if not api.claim(key).get("claimed"):
                summary.update(outcome="skipped", reason="not_claimed")
                return summary
        except ApiError as e:
            summary.update(outcome="error", reason=str(e))
            return summary

    def on_progress(steps):
        if not args.dry_run:
            try:
                api.progress(key, steps)
            except ApiError:
                pass  # progress is best effort; the verdict is what matters

    code, result = run_check(url, args.script, args.registry, on_progress)
    verdict = verdict_from(code, result)
    if verdict is None:
        summary.update(outcome="error", reason=f"check could not run (exit {code})")
        return summary
    if not args.dry_run:
        try:
            api.verdict(key, verdict)
        except ApiError as e:
            if e.status == 409:
                summary.update(outcome="skipped", reason="already_decided")
                return summary
            summary.update(outcome="error", reason=str(e))
            return summary
    summary.update(outcome=verdict["status"], dry_run=args.dry_run)
    if verdict["status"] == "rejected":
        summary["reason"] = verdict["reason"]
    else:
        summary["notify"] = notify_text(api, key, result)
        if args.with_email:
            summary["email"] = owner_email(api, key, record, result)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--all", action="store_true")
    which.add_argument("--key", metavar="requests/X.json")
    ap.add_argument("--dry-run", action="store_true",
                    help="run the checks but write no claim, progress or verdict")
    ap.add_argument("--with-email", action="store_true",
                    help="also print a fuller owner email that includes the note and article title")
    ap.add_argument("--script", default=os.path.join(HERE, "register_event.py"))
    ap.add_argument("--registry", default=os.path.join(HERE, "registered_events.json"))
    args = ap.parse_args(argv)

    token = os.environ.get("REQUEST_API_TOKEN", "")
    if not token:
        print("set REQUEST_API_TOKEN", file=sys.stderr)
        return 2
    api = Api(os.environ.get("REQUEST_API_BASE", DEFAULT_BASE), token)
    try:
        if args.all:
            items = api.pending()
        else:
            items = [{"key": args.key, "record": api.request(args.key)}]
    except ApiError as e:
        print(f"cannot read requests: {e}", file=sys.stderr)
        return 2
    failed = False
    for item in items:
        summary = process_one(api, item, args)
        failed = failed or summary["outcome"] == "error"
        print(json.dumps(summary, ensure_ascii=False), flush=True)
    if not items:
        print(json.dumps({"outcome": "none_pending"}), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
