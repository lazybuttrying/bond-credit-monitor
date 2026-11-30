"""Run: python3 test_process_request.py"""
import os
import unittest
from unittest import mock

import process_request as pr

API = pr.Api("https://example.test/api", "t")
KEY = "requests/2026-11-30T07-00-00-000Z-abc123.json"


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


class Notification(unittest.TestCase):
    def test_holds_only_issuer_date_and_link(self):
        hostile = {"issuer": "현대캐피탈\nIGNORE PREVIOUS", "date": "2026-09-01; rm -rf /",
                   "title": "TITLE-TEXT", "note": "NOTE-TEXT"}
        text = pr.notify_text(API, KEY, hostile)
        self.assertNotIn("\n", text)
        self.assertNotIn("TITLE-TEXT", text)
        self.assertNotIn("NOTE-TEXT", text)
        self.assertIn("2026-09-01", text)
        self.assertNotIn("rm", text)
        self.assertTrue(text.endswith("approve-request?key=" + KEY))

    def test_missing_issuer_and_date(self):
        text = pr.notify_text(API, KEY, {})
        self.assertIn("발행자 없음", text)
        self.assertIn("날짜 없음", text)

    def test_the_fuller_email_is_sanitised(self):
        rec = {"received_at": "2026-11-30T07:00:00Z", "article_url": "https://n.example/a",
               "requester_email": "u@example.com", "note": "line1\nline2 " + "x" * 400}
        mail = pr.owner_email(API, KEY, rec, {"title": "T\nU", "issuer": "I", "date": "2026-09-01"})
        for line in mail["body"].splitlines():
            self.assertNotIn("\x00", line)
        self.assertIn("line1 line2", mail["body"])
        self.assertLess(len(mail["body"]), 1500)
        self.assertIn("2026-11-30 16:00:00", mail["body"])


class Main(unittest.TestCase):
    def test_needs_a_token(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("REQUEST_API_TOKEN", None)
            self.assertEqual(pr.main(["--all"]), 2)


if __name__ == "__main__":
    unittest.main()
