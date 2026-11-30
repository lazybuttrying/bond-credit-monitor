"""Run: python3 test_process_request.py"""
import os
import unittest
from unittest import mock

import process_request as pr

API = pr.Api("https://example.test/api", "t")
KEY = "requests/2026-11-30T07-00-00-000Z-abc123.json"
TOKEN = "f" * 64


class Clean(unittest.TestCase):
    def test_removes_control_characters_and_caps_length(self):
        self.assertEqual(pr.clean("a\nb\r\nc d\x00e", 50), "a b c d e")
        self.assertEqual(pr.clean("x" * 500, 10), "x" * 10)
        self.assertEqual(pr.clean(None, 10), "")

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
        self.assertIn("승인 링크를 누르면", mail["body"])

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
        def __init__(self, items):
            super().__init__("https://example.test/api", "t")
            self.items, self.verdicts, self.claims = items, {}, []

        def pending(self):
            return self.items

        def claim(self, key):
            self.claims.append(key)
            return {"claimed": True}

        def progress(self, key, steps):
            return {}

        def verdict(self, key, body):
            self.verdicts[key] = body["status"]
            return {}

    def items(self, n):
        return [{"key": f"requests/k{i}.json",
                 "record": {"article_url": f"https://n.example/{'ok' if i % 2 == 0 else 'off'}{i}",
                            "requester_email": "u@example.com", "approve_token": TOKEN}} for i in range(n)]

    def run_main(self, items, argv, send=None):
        api = self.FakeApi(items)

        def fake_check(url, script, registry, on_progress):
            if "/ok" in url:
                return 0, {"ok": True, "title": "T", "issuer": "I", "date": "2026-09-01"}
            return 3, {"ok": False, "reason": "offshore", "reason_ko": "해외", "reason_en": "Offshore"}

        env = {"REQUEST_API_TOKEN": "t", "SMTP_HOST": "h", "MAIL_TO": "m@example.test"}
        sm = mock.MagicMock(side_effect=send)
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("process_request.Api", lambda base, token: api), \
                mock.patch("process_request.run_check", fake_check), \
                mock.patch("process_request.send_mail", sm), \
                mock.patch("sys.stdout"):
            rc = pr.main(["--all", "--script", "x", "--registry", "y"] + argv)
        return rc, api, sm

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
