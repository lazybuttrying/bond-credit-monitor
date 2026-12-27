"""Run: python3 test_process_request.py"""
import contextlib
import http.client
import http.server
import io
import json
import os
import socket
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import pages_deploy

import process_request as pr
import register_event as reg

API = pr.Api("https://example.test/api", "t")
KEY = "requests/2026-11-30T07-00-00-000Z-abc123.json"
TOKEN = "f" * 64


class Clean(unittest.TestCase):
    def test_removes_control_characters_and_caps_length(self):
        self.assertEqual(pr.clean("a\nb\r\nc d\x00e", 50), "a b c d e")
        self.assertEqual(pr.clean("x" * 500, 10), "x" * 10)
        self.assertEqual(pr.clean(None, 10), "")
        self.assertEqual(pr.clean("a\ud800b", 10), "ab")  # cannot be encoded in an email

    def test_article_url(self):
        self.assertEqual(pr.article_url({"article_url": "Https://E.example/A"}), "https://E.example/A")
        for bad in ("", None, "ftp://e.example", "https://", "https://e.example/a b",
                    "https://e.example/\x00", "https://e.example/\ud800", "https://e.example/a\n"):
            self.assertIsNone(pr.article_url({"article_url": bad}), repr(bad))

    def test_kst(self):
        self.assertEqual(pr.kst("2026-11-28T06:00:33.758Z"), "2026-11-28 15:00:33")
        self.assertEqual(pr.kst("not a date"), "not a date")


class Verdicts(unittest.TestCase):
    def test_accepted_rejected_and_unrunnable(self):
        self.assertEqual(pr.verdict_from(0, {"ok": True}), {"status": "accepted"})
        v = pr.verdict_from(3, {"ok": False, "reason": "offshore", "reason_ko": "해외", "reason_en": "Offshore"})
        self.assertEqual(v, {"status": "rejected", "reason": "offshore", "reason_ko": "해외", "reason_en": "Offshore"})
        self.assertIsNone(pr.verdict_from(2, None))          # setup failure: stays pending
        self.assertIsNone(pr.verdict_from(3, {"ok": False}))  # no reason: do not invent one
        self.assertIsNone(pr.verdict_from(0, None))

    def test_a_passing_read_error_decides_nothing_until_the_last_attempt(self):
        for reason in ("stage_network", "stage_http"):
            res = {"ok": False, "reason": reason, "reason_ko": "가", "reason_en": "b"}
            self.assertIsNone(pr.verdict_from(3, res))
            self.assertEqual(pr.last_verdict(res), {"status": "rejected", "reason": reason,
                                                    "reason_ko": "가", "reason_en": "b"})
        self.assertEqual(pr.verdict_from(3, {"reason": "stage_blocked"})["status"], "rejected")
        self.assertEqual(pr.last_verdict(None)["reason"], "check_failed")


class Email(unittest.TestCase):
    rec = {"received_at": "2026-11-30T07:00:00Z", "article_url": "https://n.example/a",
           "requester_email": "u@example.com", "approve_token": TOKEN,
           "note": "line1\nline2 " + "x" * 400}

    def test_the_approval_link_carries_the_token(self):
        mail = pr.owner_email(API, KEY, self.rec, {"title": "T", "issuer": "I", "date": "2026-09-01"})
        self.assertIn(f"approve-request?key={KEY}&t={TOKEN}", mail["body"])

    def test_an_old_request_without_a_token_gets_no_link(self):
        rec = dict(self.rec)
        del rec["approve_token"]
        mail = pr.owner_email(API, KEY, rec, {})
        self.assertNotIn("approve-request", mail["body"])
        self.assertIn("승인 링크를 만들 수 없습니다", mail["body"])

    def test_free_text_is_sanitised_and_capped(self):
        mail = pr.owner_email(API, KEY, self.rec, {"title": "T\nU", "issuer": "I", "date": "2026-09-01"})
        self.assertIn("line1 line2", mail["body"])
        self.assertLess(len(mail["body"]), 1600)
        self.assertIn("2026-11-30 16:00:00", mail["body"])
        self.assertEqual(mail["subject"], pr.EMAIL_SUBJECT)


class RunMail(unittest.TestCase):
    ok = {"key": KEY, "record": Email.rec, "result": {"title": "T", "issuer": "I", "date": "2026-09-01"}}
    bad = {"key": KEY.replace("abc123", "zzz999"),
           "record": {"received_at": "2026-11-30T07:05:00Z", "article_url": "https://n.example/b",
                      "requester_email": "v@example.com", "note": "spam\nspam"},
           "reason_ko": "해외에서 발행한 채권입니다.\n"}

    def test_one_accepted_request_gets_the_plain_single_email(self):
        mail = pr.build_mail(API, [self.ok], [])
        self.assertEqual(mail["subject"], pr.EMAIL_SUBJECT)
        self.assertIn("버튼을 누르면 사건이 자동으로 등록됩니다", mail["body"])

    def test_one_rejected_request_gets_a_rejection_email_with_the_reason(self):
        mail = pr.build_mail(API, [], [self.bad])
        self.assertEqual(mail["subject"], "[회사채 모니터] 사건 등록 요청 1건 (통과 0, 거절 1)")
        self.assertIn("거절 사유: 해외에서 발행한 채권입니다.", mail["body"])
        self.assertIn("메모: spam spam", mail["body"])
        self.assertNotIn("approve-request", mail["body"], "a rejected request needs no approval link")

    def test_a_mixed_run_is_one_email_with_both_sections(self):
        mail = pr.build_mail(API, [self.ok], [self.bad, self.bad])
        self.assertEqual(mail["subject"], "[회사채 모니터] 사건 등록 요청 3건 (통과 1, 거절 2)")
        body = mail["body"]
        self.assertIn("통과 1건, 거절 2건", body)
        self.assertEqual(body.count("approve-request"), 1)
        self.assertEqual(body.count("거절 사유"), 2)
        self.assertNotIn("\x00", body)

    def test_a_rejection_without_a_reason_is_still_reported(self):
        bad = dict(self.bad, reason_ko=None)
        self.assertIn("(사유 없음)", pr.build_mail(API, [], [bad])["body"])


class SendMail(unittest.TestCase):
    env = {"SMTP_HOST": "smtp.example.test", "MAIL_TO": "owner@example.test",
           "SMTP_USER": "bot@example.test", "SMTP_PASSWORD": "pw"}

    def test_settings_need_host_and_recipient(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(pr.smtp_settings())
        with mock.patch.dict(os.environ, {"SMTP_HOST": "h"}, clear=True):
            self.assertIsNone(pr.smtp_settings())
        with mock.patch.dict(os.environ, self.env, clear=True):
            s = pr.smtp_settings()
        self.assertEqual((s["port"], s["from"], s["to"]), (465, "bot@example.test", "owner@example.test"))

    def test_port_465_uses_implicit_tls_and_logs_in(self):
        with mock.patch.dict(os.environ, self.env, clear=True):
            settings = pr.smtp_settings()
        with mock.patch("process_request.smtplib.SMTP_SSL") as ssl_cls:
            server = ssl_cls.return_value.__enter__.return_value
            pr.send_mail(settings, "S", "B")
        server.login.assert_called_once_with("bot@example.test", "pw")
        msg = server.send_message.call_args[0][0]
        self.assertEqual((msg["Subject"], msg["To"], msg["From"]), ("S", "owner@example.test", "bot@example.test"))

    def test_other_ports_use_starttls(self):
        with mock.patch.dict(os.environ, dict(self.env, SMTP_PORT="587"), clear=True):
            settings = pr.smtp_settings()
        with mock.patch("process_request.smtplib.SMTP") as plain:
            server = plain.return_value.__enter__.return_value
            pr.send_mail(settings, "S", "B")
        server.starttls.assert_called_once()
        server.send_message.assert_called_once()


class PublicLog(unittest.TestCase):
    def test_redacted_view_has_no_key_link_or_email(self):
        summary = {"key": KEY, "outcome": "accepted", "mailed": True,
                   "email": {"subject": "s", "body": "approve-request?key=" + KEY + "&t=" + TOKEN},
                   "reason": "x"}
        out = pr.public_view(summary)
        text = repr(out)
        self.assertNotIn(KEY, text)
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("email", out)
        self.assertEqual(len(out["id"]), 8)
        self.assertEqual(out["outcome"], "accepted")
        self.assertEqual(out["id"], pr.public_view({"key": KEY, "outcome": "x"})["id"])


class Run(unittest.TestCase):
    """A whole run against a stand-in API, with the check and the email stubbed."""

    class FakeApi(pr.Api):
        def __init__(self, items, attempts=1):
            super().__init__("https://example.test/api", "t")
            self.items, self.attempts = items, attempts
            self.verdicts, self.claims, self.held, self.steps = {}, [], set(), []

        def pending(self):
            return [i for i in self.items if i["key"] not in self.verdicts]

        def claim(self, key):
            if key in self.held:
                return {"claimed": False}
            self.claims.append(key)
            return {"claimed": True, "attempts": self.attempts}

        def progress(self, key, steps):
            self.steps.append(steps)
            return {}

        def verdict(self, key, body):
            self.verdicts[key] = body["status"]
            return {}

    @staticmethod
    def item(name, url, **more):
        return {"key": f"requests/{name}.json",
                "record": {"article_url": url, "requester_email": "u@example.com",
                           "approve_token": TOKEN, **more}}

    def items(self, n):
        return [self.item(f"k{i}", f"https://n.example/{'ok' if i % 2 == 0 else 'off'}{i}") for i in range(n)]

    def run_main(self, items, argv, send=None, api=None):
        api = api or self.FakeApi(items)
        self.data = []

        def fake_check(url, script, registry, data, on_progress):
            self.data.append(data)
            if "/ok" in url:
                return 0, {"ok": True, "title": "T", "issuer": "I", "date": "2026-09-01"}
            if "/down" in url:
                on_progress([{"id": "read", "state": "failed"}])
                return 3, {"ok": False, "reason": "stage_http", "reason_ko": "연결 실패", "reason_en": "x"}
            if "/slow" in url:
                return None, None
            if "/crash" in url:
                raise ValueError("embedded null byte")
            return 3, {"ok": False, "reason": "offshore", "reason_ko": "해외", "reason_en": "Offshore"}

        env = {"REQUEST_API_TOKEN": "t", "SMTP_HOST": "h", "MAIL_TO": "m@example.test"}
        sm = mock.MagicMock(side_effect=send)
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("process_request.Api", lambda base, token: api), \
                mock.patch("process_request.run_check", fake_check), \
                mock.patch("process_request.send_mail", sm), \
                mock.patch("process_request.time.sleep"), \
                contextlib.redirect_stdout(out):
            rc = pr.main(["--all", "--script", "x", "--registry", "y"] + argv)
        self.out = out.getvalue()
        return rc, api, sm

    def test_the_check_reads_the_data_that_the_site_publishes(self):
        self.run_main(self.items(1), [])
        self.assertEqual(self.data, ["https://sdykim.me/bond-credit-monitor/analysis-index.json"])

    def test_one_bad_request_does_not_stop_the_others(self):
        for bad in ("https://n.example/crash", "https://n.example/slow", "https://n.example/down"):
            rc, api, sm = self.run_main([self.item("a", bad), self.item("b", "https://n.example/ok")], ["--send-mail"])
            self.assertEqual((rc, api.verdicts, sm.call_count), (1, {"requests/b.json": "accepted"}, 1), bad)
            self.assertEqual(api.steps, [], "a step is not shown as failed while the request is tried again")

    def test_a_request_that_cannot_be_checked_is_rejected_after_the_last_attempt(self):
        items = [self.item(n, "https://n.example/" + n) for n in ("crash", "slow", "down")]
        rc, api, sm = self.run_main(items, ["--send-mail"], api=self.FakeApi(items, attempts=pr.MAX_ATTEMPTS))
        self.assertEqual((rc, sorted(api.verdicts.values())), (0, ["rejected"] * 3))
        self.assertIn("연결 실패", sm.call_args[0][2])

    def test_a_link_that_cannot_be_used_is_rejected_at_once(self):
        items = [self.item("a", "https://e.example/\x00"), self.item("b", "Https://n.example/ok", note="\ud800")]
        rc, api, sm = self.run_main(items, ["--send-mail"])
        self.assertEqual((rc, api.verdicts), (0, {"requests/a.json": "rejected", "requests/b.json": "accepted"}))
        sm.call_args[0][2].encode("utf-8")

    def test_requests_held_by_another_run_do_not_use_up_places(self):
        items = self.items(14)
        api = self.FakeApi(items)
        api.held = {i["key"] for i in items[:12]}
        rc, api, _ = self.run_main(items, ["--send-mail"], api=api)
        self.assertEqual(sorted(api.verdicts), ["requests/k12.json", "requests/k13.json"])

    def test_no_check_starts_when_the_time_left_is_too_short(self):
        clock = iter([0, 0, pr.RUN_LIMIT - pr.CHECK_LIMIT + 1])
        with mock.patch("process_request.time.monotonic", lambda: next(clock)):
            rc, api, sm = self.run_main(self.items(3), ["--send-mail"])
        self.assertEqual((api.verdicts, sm.call_count), ({"requests/k0.json": "accepted"}, 1))

    def test_a_lost_answer_to_a_verdict_is_tried_again(self):
        for errors, want in (([pr.ApiError(0, "TimeoutError")], (0, "accepted")),
                             ([pr.ApiError(0, "TimeoutError"), pr.ApiError(409, "exists")], (0, "accepted")),
                             ([pr.ApiError(503, "")] * 3, (1, "error")),
                             ([pr.ApiError(409, "exists")], (0, "skipped"))):
            api = self.FakeApi(self.items(1))
            left = list(errors)

            def verdict(key, body):
                if left:
                    raise left.pop(0)
            api.verdict = verdict
            rc, _, sm = self.run_main(None, ["--send-mail"], api=api)
            self.assertEqual((rc, json.loads(self.out)["outcome"]), want, errors)
            self.assertEqual((sm.call_count, left), (1, []))

    def test_one_email_per_run_then_the_accepted_verdicts(self):
        rc, api, sm = self.run_main(self.items(4), ["--send-mail"])
        self.assertEqual(rc, 0)
        self.assertEqual(sm.call_count, 1)
        self.assertEqual(sorted(api.verdicts.values()), ["accepted", "accepted", "rejected", "rejected"])
        subject = sm.call_args[0][1]
        self.assertIn("4건 (통과 2, 거절 2)", subject)

    def test_a_failed_email_leaves_accepted_requests_pending_but_rejected_ones_decided(self):
        def boom(*a):
            raise OSError("smtp down")
        rc, api, _ = self.run_main(self.items(4), ["--send-mail"], send=boom)
        self.assertEqual(rc, 1)
        self.assertEqual(sorted(api.verdicts.values()), ["rejected", "rejected"])
        self.assertEqual(sorted(api.verdicts), ["requests/k1.json", "requests/k3.json"])

    def test_without_send_mail_every_verdict_is_written_at_once(self):
        rc, api, sm = self.run_main(self.items(2), [])
        self.assertEqual(rc, 0)
        self.assertEqual(sm.call_count, 0)
        self.assertEqual(len(api.verdicts), 2)

    def test_at_most_max_requests_are_handled_per_run(self):
        rc, api, _ = self.run_main(self.items(25), ["--send-mail", "--max", "10"])
        self.assertEqual(len(api.claims), 10)

    def test_a_dry_run_writes_and_sends_nothing(self):
        rc, api, sm = self.run_main(self.items(4), ["--send-mail", "--dry-run"])
        self.assertEqual((api.verdicts, api.claims, sm.call_count), ({}, [], 0))


@contextlib.contextmanager
def serve(routes, delay=0):
    """A local web server. routes: {path: (status, body)}; other paths answer
    200 with a page, like the site. Yields (base url, seen requests)."""
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append((self.path, self.headers.get("User-Agent"), self.headers.get("Authorization")))
            status, body = routes.get(self.path, (200, "<!DOCTYPE html>"))
            time.sleep(delay)
            with contextlib.suppress(OSError):  # the caller may have given up
                self.send_response(status)
                self.end_headers()
                self.wfile.write(body.encode())

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}):
            yield f"http://127.0.0.1:{server.server_port}", seen
    finally:
        server.shutdown()
        server.server_close()


class ApiCalls(unittest.TestCase):
    def test_the_user_agent_is_not_the_one_that_the_site_refuses(self):
        with serve({"/api/admin/pending": (200, '{"ok": true, "pending": []}')}) as (base, seen):
            self.assertEqual(pr.Api(base + "/api", "tok").pending(), [])
        self.assertEqual(seen, [("/api/admin/pending", pr.USER_AGENT, "Bearer tok")])
        self.assertNotIn("urllib", pr.USER_AGENT.lower())

    def test_every_failure_is_an_api_error(self):
        with serve({"/api/admin/pending": (403, "error code: 1010"), "/list/admin/pending": (200, "[]"),
                    "/empty/admin/pending": (200, "{}")}) as (base, _):
            for path, status in (("/api", 403), ("/list", 0), ("/empty", 0), ("/html", 0)):
                with self.assertRaises(pr.ApiError) as e:
                    pr.Api(base + path, "t").pending()
                self.assertEqual(e.exception.status, status, path)
        with serve({}, delay=1) as (base, _), self.assertRaises(pr.ApiError) as e:
            pr.Api(base, "t").call("GET", "/x", timeout=0.2)
        self.assertEqual(e.exception.status, 0)
        with socket.socket() as s:  # a port that nothing listens on
            s.bind(("127.0.0.1", 0))
            with self.assertRaises(pr.ApiError):
                pr.Api(f"http://127.0.0.1:{s.getsockname()[1]}", "t").pending()


class RunCheck(unittest.TestCase):
    def check(self, code, limit=20):
        with tempfile.TemporaryDirectory() as d:
            script = Path(d, "check.py")
            script.write_text(textwrap.dedent(code), encoding="utf-8")
            steps = []
            t = time.monotonic()
            res = pr.run_check("https://e.example/a", str(script), "reg", "data", steps.append, limit)
            return res, steps, time.monotonic() - t

    def test_a_check_that_hangs_is_stopped(self):
        res, _, took = self.check("import time; time.sleep(60)", limit=1)
        self.assertEqual(res, (None, None))
        self.assertLess(took, 10)

    def test_the_result_and_the_steps_come_back(self):
        res, steps, _ = self.check("""
            import json, sys
            a = sys.argv
            json.dump({"steps": [{"id": "read", "state": "done"}]}, open(a[a.index("--progress-file") + 1], "w"))
            print(json.dumps({"ok": True, "data": a[a.index("--data") + 1]}))
            """)
        self.assertEqual(res, (0, {"ok": True, "data": "data"}))
        self.assertEqual(steps, [[{"id": "read", "state": "done"}]])


class PublishedData(unittest.TestCase):
    """register_event.py on the published index, whose issuer series are apart."""
    dates = [f"202611{d:02d}" for d in range(2, 27)]
    index = json.dumps({"dates": dates, "groups": {g: [50.0] * 25 for g in ("market", "bank", "corp")},
                        "issuers": {"가나다건설": {"g": "corp", "i": 0}}})

    def register(self, base, date, title="가나다건설 회사채 발행"):
        article = f"Title: {title}\nPublished Time: {date}\n\nMarkdown Content:\n회사채"
        out = io.StringIO()
        with mock.patch("register_event.fetch_article", lambda url: (article, None)), \
                mock.patch("register_event.translate_en", lambda text: None), \
                mock.patch("register_event.time.sleep"), \
                mock.patch.object(sys, "argv", ["x", "--url", "https://e.example/a", "--dry-run", "--registry",
                                                "/nonexistent", "--data", base + "/analysis-index.json"]), \
                contextlib.redirect_stdout(out):
            rc = reg.main()
        return rc, json.loads(out.getvalue())

    def test_dates_and_series_come_from_the_site(self):
        series = json.dumps({"s": [60.0] * 25})
        with serve({"/analysis-index.json": (200, self.index), "/analysis-issuers/0.json": (200, series)}) as (base, seen):
            rc, res = self.register(base, "2026-11-20")
            self.assertEqual((rc, res["ok"], res["issuer"]), (0, True, "가나다건설"))
            self.assertEqual([s[0] for s in seen], ["/analysis-index.json", "/analysis-issuers/0.json"])
            self.assertEqual(self.register(base, "2026-11-27")[1]["reason"], "out_range")

    def test_a_short_failure_of_the_site_is_tried_again(self):
        answers = [OSError("reset"), "<!DOCTYPE html>", http.client.IncompleteRead(b""), self.index]

        def answer(url, ua, timeout=30):
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        with mock.patch("register_event._open", answer), mock.patch("register_event.time.sleep"):
            with self.assertRaises(reg.DataError):
                reg.load_analysis("https://e.example/analysis-index.json")
            answers[:0] = [OSError("reset")]
            self.assertEqual(reg.load_analysis("https://e.example/analysis-index.json")["dates"], self.dates)
        self.assertEqual(answers, [])

    def test_data_that_cannot_be_read_decides_nothing(self):
        with serve({}) as (base, _):  # the site answers a missing file with a page
            rc, res = self.register(base, "2026-11-20")
            self.assertEqual((rc, res["reason"]), (2, "no_data_file"))
            self.assertIsNone(pr.verdict_from(rc, res))
        with serve({"/analysis-index.json": (200, self.index)}) as (base, _):
            self.assertEqual(self.register(base, "2026-11-20")[0], 2, "no issuer series")


class Deploy(unittest.TestCase):
    def test_a_site_without_its_data_files_is_not_deployed(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pages = {"index.html": "", "curves/index.html":
                     '<script src="https://cdn.example/p.js"></script><script src="../market_data.js"></script>'
                     '<script src="/bond-credit-monitor/monitor/data.js?v=2"></script>'}
            data = ["market_data.js", "monitor/data.js", "analysis-index.json", "analysis-issuers/0.json",
                    "events-data/a.json", "intraday-data/202611.json"]
            for name, text in {**pages, "_worker.js": "w", **dict.fromkeys(data, "x")}.items():
                Path(root, name).parent.mkdir(parents=True, exist_ok=True)
                Path(root, name).write_text(text, encoding="utf-8")
            env = {"CLOUDFLARE_API_TOKEN": "t", "CLOUDFLARE_ACCOUNT_ID": "a"}
            quiet = contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO())
            with mock.patch.dict(os.environ, env), mock.patch("pages_deploy.deploy", return_value=0) as deploy, \
                    quiet[0], quiet[1]:
                self.assertEqual(pages_deploy.main(["--bundle", d]), 0)
                self.assertEqual(deploy.call_count, 1)
                for name in data:
                    text = Path(root, name).read_text(encoding="utf-8")
                    Path(root, name).unlink()
                    self.assertEqual(pages_deploy.main(["--bundle", d]), 2, name)
                    Path(root, name).write_text(text, encoding="utf-8")
                self.assertEqual(deploy.call_count, 1)


class Main(unittest.TestCase):
    def test_needs_a_token(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(pr.main(["--all"]), 2)

    def test_send_mail_needs_smtp_settings_and_excludes_with_email(self):
        with mock.patch.dict(os.environ, {"REQUEST_API_TOKEN": "t"}, clear=True):
            self.assertEqual(pr.main(["--all", "--send-mail"]), 2)
        env = {"REQUEST_API_TOKEN": "t", "SMTP_HOST": "h", "MAIL_TO": "m@example.test"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(pr.main(["--all", "--send-mail", "--with-email"]), 2)

    def test_an_empty_base_falls_back_to_the_default(self):
        seen = {}

        class Stub(pr.Api):
            def __init__(self, base, token):
                seen["base"] = base
                super().__init__(base, token)

            def pending(self):
                return []

        with mock.patch.dict(os.environ, {"REQUEST_API_TOKEN": "t", "REQUEST_API_BASE": ""}, clear=True), \
                mock.patch("process_request.Api", Stub):
            self.assertEqual(pr.main(["--all"]), 0)
        self.assertEqual(seen["base"], pr.DEFAULT_BASE)


if __name__ == "__main__":
    unittest.main()
