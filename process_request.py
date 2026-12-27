#!/usr/bin/env python3
"""Check pending event-registration requests through the request worker's
admin API. No AI is involved: it is a plain script that a GitHub Actions
workflow (check-requests.yml) runs.

For each pending request it claims the request, runs the six-step check
(register_event.py in --dry-run mode, the same code the registration workflow
uses), pushes the live step progress, and writes the verdict. With --send-mail
it then sends the owner ONE email for the whole run: the accepted requests with
their approval links, and the rejected ones with the reason. One email per run
keeps a flood of junk requests from flooding the mailbox. A rejected request's
verdict is written at once, so the page shows it quickly. An accepted request's
verdict is written only after the email went out, so a failed email leaves it
pending and it is retried. At most --max requests are handled per run (default
10); the rest wait for the next run.

A request whose article could not be read for now (network error, site error,
time limit) stays pending and is tried again by a later run. After MAX_ATTEMPTS
tries it is rejected, so it never holds up the requests behind it. Each check
has a time limit, and a run starts no new check when the time left is too short.

The check uses the trade data that the site publishes (analysis-index.json),
not the copy in this repository, which is older.

Environment:
  REQUEST_API_TOKEN  required for anything but --dry-run. Bearer token for the
                     worker's /api/admin/* endpoints (the worker's ADMIN_TOKEN).
  REQUEST_API_BASE   optional, default https://sdykim.me/bond-credit-monitor/api
                     The trade data is read from the site above it (--data overrides it).
  With --send-mail:
  SMTP_HOST, MAIL_TO       required
  SMTP_PORT                optional, default 465 (implicit TLS); any other port uses STARTTLS
  SMTP_USER, SMTP_PASSWORD optional login
  MAIL_FROM                optional, default SMTP_USER

Usage:
  process_request.py --all --send-mail   # what the workflow runs
  process_request.py --key requests/X.json
  process_request.py --all --dry-run     # run the checks, write and send nothing

Public logs. This repository is public, and so are its Actions logs. The request
key and the owner's approval link are credentials, so with --send-mail (or
--redact) the output holds only a short id (a hash of the key), the outcome and
a reason code. Never print the key, the approval link, the requester's email or
the note in that mode.

Anyone can submit a request, so its link, note and email are untrusted text.
Nothing here executes or interprets them; the email body is plain text built
with control characters removed and lengths capped.
"""
import argparse
import hashlib
import http.client
import json
import os
import re
import smtplib
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_BASE = "https://sdykim.me/bond-credit-monitor/api"
KST = timezone(timedelta(hours=9))
EMAIL_SUBJECT = "[회사채 모니터] 새 사건 등록 요청 1건"
MAX_PER_RUN = 10
# Cloudflare in front of the site refuses Python's default user agent (403, 1010).
USER_AGENT = "bond-request-checker/1.0"
MAX_ATTEMPTS = 5      # tries before a request that cannot be checked is rejected
CHECK_LIMIT = 150     # seconds for one check
RUN_LIMIT = 420       # seconds for all checks of a run; the workflow stops at 600
VERDICT_TRIES = 3
# The article could not be read for now. This says nothing about the article.
TEMPORARY = ("stage_network", "stage_http")
BAD_URL = {"status": "rejected", "reason": "bad_url",
           "reason_ko": "기사 링크 형식이 올바르지 않습니다.",
           "reason_en": "The article link is not valid."}
CHECK_FAILED = {"status": "rejected", "reason": "check_failed",
                "reason_ko": "여러 번 시도했지만 기사를 검사하지 못했습니다.",
                "reason_en": "The article could not be checked after several tries."}


class ApiError(Exception):
    """A failed API call. status is 0 when no usable answer came back."""

    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body[:200]}" if status else f"no answer ({body[:200]})")
        self.status, self.body = status, body


class Api:
    def __init__(self, base, token):
        self.base, self.token = base.rstrip("/"), token

    def call(self, method, path, body=None, timeout=30):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, method=method, data=data)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("User-Agent", USER_AGENT)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                answer = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                text = e.read().decode("utf-8", "replace")
            except (OSError, http.client.HTTPException):
                text = ""
            raise ApiError(e.code, text)
        except (OSError, http.client.HTTPException, ValueError) as e:
            raise ApiError(0, type(e).__name__)  # no connection, time out, not JSON
        if not isinstance(answer, dict):
            raise ApiError(0, "not a JSON object")
        return answer

    def field(self, path, name):
        answer = self.call("GET", path)
        if name not in answer:
            raise ApiError(0, f"no {name} in the answer")
        return answer[name]

    def pending(self):
        return self.field("/admin/pending", "pending")

    def request(self, key):
        return self.field("/admin/request?key=" + key, "record")

    def claim(self, key):
        return self.call("POST", "/admin/claim?key=" + key)

    def progress(self, key, steps):
        return self.call("POST", "/admin/progress?key=" + key, {"steps": steps}, timeout=10)

    def verdict(self, key, body):
        return self.call("POST", "/admin/verdict?key=" + key, body)

    def approved(self):
        return self.field("/admin/approved", "approved")

    def registration(self, key, body):
        return self.call("POST", "/admin/registration?key=" + key, body)

    def approve_url(self, key, token):
        return f"{self.base}/approve-request?key={key}&t={token}"


def article_url(record):
    """The request's link with a lower-case scheme (phones type Https://), or
    None when it is not a link that can be passed on. The worker refuses such
    links too, but older stored requests may hold one."""
    url = str(record.get("article_url") or "")
    if not re.fullmatch(r"https?://[^\s\x00-\x1f\x7f-\x9f\ud800-\udfff]+", url, re.I):
        return None
    scheme, rest = url.split(":", 1)
    return scheme.lower() + ":" + rest


def clean(value, limit):
    """Untrusted text for the email: no control characters, line breaks or
    lone surrogates (they cannot be encoded), collapsed spaces, capped length."""
    value = re.sub(r"[\ud800-\udfff]", "", str(value or ""))
    text = re.sub(r"[\x00-\x1f\x7f  ]+", " ", value)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def kst(iso):
    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return t.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return clean(iso, 40)


def approval_line(api, key, record):
    token = str(record.get("approve_token") or "")
    if len(token) < 32:
        return "승인 링크를 만들 수 없습니다 (승인 토큰이 없는 오래된 요청)"
    return api.approve_url(key, token)


def accepted_lines(api, key, record, result):
    return [
        f"- 접수 시각(KST): {kst(record.get('received_at'))}",
        f"- 기사 링크: {clean(record.get('article_url'), 500)}",
        f"- 검사 결과: {clean(result.get('title'), 120)}"
        f" / 발행자 {clean(result.get('issuer') or '없음', 60)}"
        f" / 날짜 {clean(result.get('date'), 20)}",
        f"- 요청자 이메일: {clean(record.get('requester_email'), 200)}",
        f"- 메모: {clean(record.get('note'), 200) or '(없음)'}",
        f"- 승인하기: {approval_line(api, key, record)}",
    ]


def rejected_lines(record, reason_ko):
    return [
        f"- 접수 시각(KST): {kst(record.get('received_at'))}",
        f"- 기사 링크: {clean(record.get('article_url'), 500)}",
        f"- 거절 사유: {clean(reason_ko, 200) or '(사유 없음)'}",
        f"- 요청자 이메일: {clean(record.get('requester_email'), 200)}",
        f"- 메모: {clean(record.get('note'), 200) or '(없음)'}",
    ]


APPROVE_NOTE = "승인 링크를 열어 버튼을 누르면 사건이 자동으로 등록됩니다. 같은 링크를 다시 열면 결과를 볼 수 있습니다."


def owner_email(api, key, record, result):
    """The email for a single accepted request."""
    lines = ["새 사건 등록 요청 1건이 접수되었습니다. 자동 검사를 통과했습니다.", ""]
    lines += accepted_lines(api, key, record, result)
    lines += ["", APPROVE_NOTE]
    return {"subject": EMAIL_SUBJECT, "body": "\n".join(lines)}


def build_mail(api, accepted, rejected):
    """One email for a run. accepted: [{key, record, result}], rejected:
    [{key, record, reason_ko}]. A single accepted request and nothing else
    gets the plain single-request email."""
    if len(accepted) == 1 and not rejected:
        a = accepted[0]
        return owner_email(api, a["key"], a["record"], a["result"])
    n = len(accepted) + len(rejected)
    lines = [f"새 사건 등록 요청 {n}건을 검사했습니다. 통과 {len(accepted)}건, 거절 {len(rejected)}건.", ""]
    if accepted:
        lines += [f"[통과 {len(accepted)}건]", APPROVE_NOTE, ""]
        for i, a in enumerate(accepted, 1):
            lines += [f"{i}."] + accepted_lines(api, a["key"], a["record"], a["result"]) + [""]
    if rejected:
        lines += [f"[거절 {len(rejected)}건: 승인할 필요가 없습니다]", ""]
        for i, r in enumerate(rejected, 1):
            lines += [f"{i}."] + rejected_lines(r["record"], r["reason_ko"]) + [""]
    subject = f"[회사채 모니터] 사건 등록 요청 {n}건 (통과 {len(accepted)}, 거절 {len(rejected)})"
    return {"subject": subject, "body": "\n".join(lines).rstrip()}


def smtp_settings():
    """SMTP settings from the environment, or None when host or recipient is unset."""
    env = os.environ
    host, to = env.get("SMTP_HOST", ""), env.get("MAIL_TO", "")
    if not host or not to:
        return None
    user = env.get("SMTP_USER", "")
    return {"host": host, "port": int(env.get("SMTP_PORT") or 465), "user": user,
            "password": env.get("SMTP_PASSWORD", ""), "to": to,
            "from": env.get("MAIL_FROM") or user}


def send_mail(settings, subject, body):
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, settings["from"], settings["to"]
    msg.set_content(body)
    ctx = ssl.create_default_context()
    if settings["port"] == 465:
        server = smtplib.SMTP_SSL(settings["host"], settings["port"], context=ctx, timeout=30)
    else:
        server = smtplib.SMTP(settings["host"], settings["port"], timeout=30)
    with server as conn:
        if settings["port"] != 465:
            conn.starttls(context=ctx)
        if settings["user"]:
            conn.login(settings["user"], settings["password"])
        conn.send_message(msg)


def run_check(url, script, registry, data, on_progress, limit=CHECK_LIMIT, dry_run=True):
    """Run the check as a subprocess and call on_progress(steps) whenever its
    progress file changes. Returns (exit code, result dict or None). A check
    that runs longer than limit seconds is stopped: its exit code is None.
    With dry_run=False the script also adds the event to the registry."""
    fd, pfile = tempfile.mkstemp(prefix="progress-", suffix=".json")
    os.close(fd)
    os.remove(pfile)
    cmd = [sys.executable, script, "--url", url,
           "--registry", registry, "--data", data, "--progress-file", pfile]
    if dry_run:
        cmd.append("--dry-run")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)
    out = {}
    reader = threading.Thread(
        target=lambda: out.update(stdout=proc.stdout.read(), stderr=proc.stderr.read()),
        daemon=True)
    reader.start()
    deadline = time.monotonic() + limit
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

    stopped = False
    try:
        while proc.poll() is None:
            if time.monotonic() > deadline:
                stopped = True
                break
            push()
            time.sleep(0.4)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        reader.join(timeout=10)
        if not reader.is_alive():
            proc.stdout.close()
            proc.stderr.close()
        if not stopped:
            push()
        for leftover in (pfile, pfile + ".tmp"):
            try:
                os.remove(leftover)
            except OSError:
                pass
    if stopped:
        return None, None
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
    run or the article could not be read for now (the request then stays
    pending and is retried)."""
    if code == 0 and result and result.get("ok"):
        return {"status": "accepted"}
    if code == 3 and result and result.get("reason") and result["reason"] not in TEMPORARY:
        return {"status": "rejected", "reason": result["reason"],
                "reason_ko": result.get("reason_ko", ""),
                "reason_en": result.get("reason_en", "")}
    return None


def last_verdict(result):
    """The rejection for a request that could not be checked after MAX_ATTEMPTS
    tries: the read error when there is one, else a general reason."""
    if result and result.get("reason") in TEMPORARY:
        return {"status": "rejected", "reason": result["reason"],
                "reason_ko": result.get("reason_ko", ""),
                "reason_en": result.get("reason_en", "")}
    return dict(CHECK_FAILED)


def write_verdict(api, key, verdict, summary):
    """Write a verdict. An accepted request that stays pending would be emailed
    again, so a lost answer is tried again."""
    return write_once(api.verdict, key, verdict, summary)


def write_once(write, key, body, summary):
    """Call write(key, body), which the worker accepts once per key, and try
    again when no answer came back. Returns True when it was written."""
    for attempt in range(1, VERDICT_TRIES + 1):
        try:
            write(key, body)
            return True
        except ApiError as e:
            if e.status == 409 and attempt > 1:
                return True  # an earlier try was stored, only its answer was lost
            if e.status == 409:
                summary.update(outcome="skipped", reason="already_decided")
                return False
            if attempt == VERDICT_TRIES or 400 <= e.status < 500 and e.status != 429:
                summary.update(outcome="error", reason=str(e))
                return False
        time.sleep(2 ** attempt)
    return False


def evaluate(api, item, args):
    """Claim and check one request. Returns (summary, detail); detail is None
    unless the check ran to a verdict. A rejected request's verdict is written
    here. An accepted request's verdict is written here only when no email is
    to be sent first."""
    key, record = item["key"], item["record"]
    summary = {"key": key}
    attempts = 1
    if not args.dry_run:
        try:
            claim = api.claim(key)
        except ApiError as e:
            summary.update(outcome="error", reason=str(e))
            return summary, None
        if not claim.get("claimed"):
            summary.update(outcome="skipped", reason="not_claimed")
            return summary, None
        attempts = int(claim.get("attempts") or 1)

    def on_progress(steps):
        # A failed step is shown by the verdict. Until there is one the request
        # may be tried again, so the page must not show it as failed.
        if not args.dry_run and not any(s.get("state") == "failed" for s in steps):
            try:
                api.progress(key, steps)
            except ApiError:
                pass  # progress is best effort; the verdict is what matters

    url = article_url(record)
    if url is None:
        result, verdict = None, dict(BAD_URL)
    else:
        try:
            code, result = run_check(url, args.script, args.registry, args.data, on_progress)
            why = "time limit" if code is None else f"exit {code}"
        except Exception as e:  # one odd request must not stop the run
            code, result, why = None, None, type(e).__name__
        verdict = verdict_from(code, result)
        if verdict is None and attempts >= MAX_ATTEMPTS:
            verdict = last_verdict(result)
        if verdict is None:
            why = (result or {}).get("reason") or why
            summary.update(outcome="error", reason=f"could not check, will try again ({why})")
            return summary, None
    detail = {"key": key, "record": record, "result": result or {}, "verdict": verdict}
    write_now = not args.dry_run and (verdict["status"] == "rejected" or not args.send_mail)
    if write_now and not write_verdict(api, key, verdict, summary):
        return summary, None
    summary.update(outcome=verdict["status"], dry_run=args.dry_run)
    if verdict["status"] == "rejected":
        summary["reason"] = verdict["reason"]
    return summary, detail


def send_run_mail(api, args, pairs):
    """Send the one email for this run and then write the accepted verdicts.
    pairs: [(summary, detail)] for requests whose check ran. Returns True when
    nothing went wrong."""
    accepted = [(s, d) for s, d in pairs if d["verdict"]["status"] == "accepted"]
    rejected = [(s, d) for s, d in pairs if d["verdict"]["status"] == "rejected"]
    if not accepted and not rejected:
        return True
    mail = build_mail(
        api,
        [{"key": d["key"], "record": d["record"], "result": d["result"]} for _, d in accepted],
        [{"key": d["key"], "record": d["record"], "reason_ko": d["verdict"].get("reason_ko")} for _, d in rejected])
    try:
        send_mail(args.smtp, mail["subject"], mail["body"])
    except Exception as e:  # the class name only: details could carry the SMTP login
        for s, _ in accepted:
            s.update(outcome="error", mailed=False, reason=f"mail failed ({type(e).__name__})")
        for s, _ in rejected:
            s["mailed"] = False
        return False
    for s, d in accepted:
        s["mailed"] = True
        write_verdict(api, d["key"], d["verdict"], s)
    for s, _ in rejected:
        s["mailed"] = True
    return True


def public_view(summary):
    """What is safe to print into a public log: no key, no link, no email."""
    out = {"id": hashlib.sha256(summary["key"].encode()).hexdigest()[:8]}
    for k in ("outcome", "reason", "mailed"):
        if k in summary:
            out[k] = summary[k]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--all", action="store_true")
    which.add_argument("--key", metavar="requests/X.json")
    ap.add_argument("--dry-run", action="store_true",
                    help="run the checks but write no claim, progress or verdict")
    ap.add_argument("--send-mail", action="store_true",
                    help="email the owner once per run about the accepted and rejected requests "
                         "(needs SMTP_HOST and MAIL_TO); implies --redact")
    ap.add_argument("--max", type=int, default=MAX_PER_RUN, metavar="N",
                    help=f"handle at most N requests per run (default {MAX_PER_RUN})")
    ap.add_argument("--redact", action="store_true",
                    help="print only a short id, the outcome and a reason code (for public logs)")
    ap.add_argument("--with-email", action="store_true",
                    help="print the email this run would send, as a last JSON line (not with --redact)")
    ap.add_argument("--script", default=os.path.join(HERE, "register_event.py"))
    ap.add_argument("--registry", default=os.path.join(HERE, "registered_events.json"))
    ap.add_argument("--data", help="trade data for the check: a file or the URL of an "
                                   "analysis-index.json (default: the one the site publishes)")
    args = ap.parse_args(argv)

    token = os.environ.get("REQUEST_API_TOKEN", "")
    if not token:
        print("set REQUEST_API_TOKEN", file=sys.stderr)
        return 2
    args.smtp = smtp_settings() if args.send_mail else None
    if args.send_mail and args.smtp is None:
        print("--send-mail needs SMTP_HOST and MAIL_TO", file=sys.stderr)
        return 2
    redact = args.redact or args.send_mail
    if redact and args.with_email:
        print("--with-email cannot be combined with --redact or --send-mail", file=sys.stderr)
        return 2
    base = (os.environ.get("REQUEST_API_BASE") or DEFAULT_BASE).rstrip("/")
    api = Api(base, token)
    args.data = args.data or re.sub(r"/api$", "", base) + "/analysis-index.json"
    try:
        if args.all:
            items = api.pending()
        else:
            items = [{"key": args.key, "record": api.request(args.key)}]
    except ApiError as e:
        print(f"cannot read requests: {e}", file=sys.stderr)
        return 2
    summaries, pairs = [], []
    started, handled = time.monotonic(), 0
    for item in items:
        if handled >= args.max or time.monotonic() - started > RUN_LIMIT - CHECK_LIMIT:
            break
        try:
            summary, detail = evaluate(api, item, args)
        except Exception as e:  # the requests checked so far must still be mailed
            summary, detail = {"key": item["key"], "outcome": "error", "reason": type(e).__name__}, None
        summaries.append(summary)
        # A request that another run holds does not use up a place in this one.
        handled += summary["outcome"] != "skipped"
        if detail:
            pairs.append((summary, detail))
    mail_ok = True
    if args.send_mail and not args.dry_run:
        mail_ok = send_run_mail(api, args, pairs)
    failed = not mail_ok or any(s["outcome"] == "error" for s in summaries)
    for summary in summaries:
        print(json.dumps(public_view(summary) if redact else summary, ensure_ascii=False), flush=True)
    if args.with_email and pairs:
        print(json.dumps({"mail": build_mail(
            api,
            [{"key": d["key"], "record": d["record"], "result": d["result"]}
             for _, d in pairs if d["verdict"]["status"] == "accepted"],
            [{"key": d["key"], "record": d["record"], "reason_ko": d["verdict"].get("reason_ko")}
             for _, d in pairs if d["verdict"]["status"] == "rejected"])}, ensure_ascii=False), flush=True)
    if not items:
        print(json.dumps({"outcome": "none_pending"}), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
