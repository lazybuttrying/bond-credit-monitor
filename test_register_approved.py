"""Registration of approved requests: register_approved.py against a real git
remote in a temporary folder, with the worker's API and the article check
stubbed. Also the clean-up of article text on its way into the page.

Run: python3 test_register_approved.py
"""
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import publish_registered
import register_approved as ra
import register_event as reg
from process_request import MAX_ATTEMPTS, ApiError

# Stands in for register_event.py. What it does depends on the article link.
CHECK = '''
import json, os, subprocess, sys
a = sys.argv
url, path = a[a.index("--url") + 1], a[a.index("--registry") + 1]
name = url.rsplit("/", 1)[1]
reg = json.load(open(path))
def out(code, **result):
    print(json.dumps(result)); sys.exit(code)
if name == "offshore": out(3, ok=False, reason="offshore", reason_ko="해외")
if name == "down": out(3, ok=False, reason="stage_http", reason_ko="연결 실패")
if name == "nodata": out(2, ok=False, reason="no_data_file")
if name == "broken":
    open(path, "w").write("[{"); sys.exit(1)
if any(e["id"] == "reg-" + name for e in reg): out(3, ok=False, reason="duplicate", reason_ko="중복")
other = os.environ.get("OTHER_CLONE")
if other and not os.path.exists(other + "/done"):  # someone else pushes while this check runs
    open(other + "/done", "w").close()
    json.dump(reg + [{"id": "reg-from-an-issue"}], open(other + "/registered_events.json", "w"))
    subprocess.run(f"cd {other} && git commit -qam other && git push -q origin main", shell=True, check=True)
if "--dry-run" not in a: json.dump(reg + [{"id": "reg-" + name}], open(path, "w"))
out(0, ok=True, id="reg-" + name)
'''


class FakeApi:
    """The worker's side: the approved list and the reported outcomes."""

    def __init__(self, *names, attempts=0):
        self.items = [{"key": f"requests/{n}.json", "article_url": f"https://e.example/{n}", "attempts": attempts}
                      for n in names]
        self.reported, self.on_report = {}, None

    def approved(self):
        return [i for i in self.items if self.reported.get(i["key"], {"status": "retry"})["status"] == "retry"]

    def registration(self, key, body):
        if self.on_report:
            self.on_report(key, body)
        self.reported[key] = body

    def outcomes(self):
        return {k[len("requests/"):-len(".json")]: v["status"] for k, v in self.reported.items()}


class Approved(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "REQUEST_API_TOKEN": "t",
               "GITHUB_OUTPUT": str(self.dir / "output")}
        for who in ("AUTHOR", "COMMITTER"):
            env.update({f"GIT_{who}_NAME": "t", f"GIT_{who}_EMAIL": "t@example.test"})
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        self.sh("git init -q --bare -b main remote.git && git clone -q remote.git seed 2>/dev/null"
                " && cd seed && git checkout -q -B main && echo '[]' > registered_events.json"
                " && git add . && git commit -qm start && git push -q origin main")
        # Shallow, like the checkout in the workflow.
        self.sh(f"git clone -q --depth 1 file://{self.dir}/remote.git repo")
        self.repo = self.dir / "repo"
        (self.dir / "check.py").write_text(CHECK, encoding="utf-8")

    def sh(self, cmd):
        return subprocess.run(cmd, shell=True, check=True, cwd=self.dir, capture_output=True, text=True).stdout.strip()

    def on_main(self):
        return [e["id"] for e in json.loads(self.sh("git -C remote.git show main:registered_events.json"))]

    def run_main(self, api, *argv):
        self.out = io.StringIO()
        with mock.patch("register_approved.Api", lambda base, token: api), \
                mock.patch("process_request.time.sleep"), \
                contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out):
            return ra.main(["--repo", str(self.repo), "--script", str(self.dir / "check.py"), *argv])

    def published(self):
        out = self.dir / "output"
        return out.exists() and "publish=true" in out.read_text()

    def test_events_are_reported_only_after_they_are_on_main(self):
        api = FakeApi("a", "b")
        seen = []
        api.on_report = lambda key, body: seen.append((body["event_id"], self.on_main()))
        self.assertEqual(self.run_main(api, "--push"), 0)
        self.assertEqual(seen, [("reg-a", ["reg-a", "reg-b"]), ("reg-b", ["reg-a", "reg-b"])])
        self.assertEqual(self.sh("git -C remote.git log -1 --format=%s main"), "Register approved event reg-a, reg-b")
        self.assertTrue(self.published())
        self.assertNotIn("requests/", self.out.getvalue(), "the log is public and the key is a credential")
        self.assertEqual(self.run_main(api, "--push"), 0)
        self.assertIn("none_approved", self.out.getvalue())

    def test_without_push_nothing_changes(self):
        api = FakeApi("a", "broken")
        self.run_main(api)
        self.assertEqual((self.on_main(), api.reported, self.published()), ([], {}, False))
        self.assertEqual(self.sh("git -C repo status --porcelain"), "")

    def test_a_push_by_someone_else_in_between_is_kept(self):
        self.sh("git clone -q remote.git other")
        api = FakeApi("a", "offshore")
        with mock.patch.dict(os.environ, {"OTHER_CLONE": str(self.dir / "other")}):
            self.run_main(api, "--push")
        self.assertEqual(self.on_main(), ["reg-from-an-issue", "reg-a"])
        self.assertEqual(api.outcomes(), {"a": "registered", "offshore": "failed"})

    def test_nothing_is_reported_as_registered_when_every_push_is_refused(self):
        hook = self.dir / "remote.git/hooks/pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        api = FakeApi("a", "offshore")
        self.assertEqual(self.run_main(api, "--push"), 1)
        self.assertEqual((self.on_main(), api.outcomes(), self.published()), ([], {"offshore": "failed"}, False))
        hook.unlink()
        self.assertEqual(self.run_main(api, "--push"), 0, "the next run can start and finishes it")
        self.assertEqual((self.on_main(), api.outcomes()["a"]), (["reg-a"], "registered"))

    def test_a_lost_report_becomes_a_duplicate_and_is_published(self):
        api = FakeApi("a")

        def lost(key, body):
            raise ApiError(0, "TimeoutError")
        api.on_report = lost
        self.assertEqual(self.run_main(api, "--push"), 1)
        (self.dir / "output").unlink()
        api.on_report = None
        self.assertEqual(self.run_main(api, "--push"), 0)
        self.assertEqual((self.on_main(), api.outcomes(), self.published()), (["reg-a"], {"a": "duplicate"}, True))

    def test_temporary_problems_are_tried_again_and_then_given_up(self):
        names = ("down", "nodata", "broken", "a")
        api = FakeApi(*names)
        self.assertEqual(self.run_main(api, "--push"), 1)
        self.assertEqual(api.outcomes(), {"down": "retry", "nodata": "retry", "broken": "retry", "a": "registered"})
        self.assertEqual(self.on_main(), ["reg-a"], "a half-written registry is not kept")
        api = FakeApi(*names[:3], attempts=MAX_ATTEMPTS - 1)
        self.run_main(api, "--push")
        self.assertEqual(set(api.outcomes().values()), {"failed"})
        self.assertTrue(all(b["reason_ko"] for b in api.reported.values()))

    def test_push_refuses_a_checkout_with_work_in_it(self):
        for cmd in ("echo x >> registered_events.json", "git checkout -q . && git commit -q --allow-empty -m mine",
                    "git checkout -q -b topic origin/main"):
            self.sh("cd repo && " + cmd)
            api = FakeApi("a")
            self.assertEqual(self.run_main(api, "--push"), 2, cmd)
            self.assertEqual((self.on_main(), api.reported), ([], {}))
        self.assertIn("mine", self.sh("git -C repo log --format=%s main"))


class ArticleText(unittest.TestCase):
    """Article text and links are written by others and end up in the page."""
    BAD = "</script><img src=x onerror=alert(1)> 회사채"

    def test_a_registered_card_holds_no_markup(self):
        dates = [f"202609{d:02d}" for d in range(1, 29)]
        ana = {"dates": dates, "issuers": {}, "groups": {g: [50.0] * 28 for g in ("market", "bank", "corp")}}
        url = reg.safe_url("https://e.example/a\"onmouseover='alert(1)'<b>")
        parsed = {"title": self.BAD, "dateStr": "20260915",
                  "body": "회사채 3,000억원 발행 규모가 <img src=x onerror=alert(2) 로 알려졌다고 한다."}
        with mock.patch("register_event.translate_en", lambda text: "</script><b>x"):
            card, reason = reg.build_payload(ana, parsed, url, reg.outlet_for(url), {})
        self.assertIsNone(reason)
        self.assertEqual(len(card["topic"]), 1)
        text = json.dumps(card, ensure_ascii=False)
        self.assertNotRegex(text, "[<>]")
        self.assertNotRegex(card["sources"][0]["url"], "[\"'<>]")
        plain = "https://e.example/a?x=1&y=%20#z"
        self.assertEqual(reg.safe_url(plain), plain)

    def test_the_inline_list_cannot_close_its_script_element(self):
        with tempfile.TemporaryDirectory() as d:
            page, registry = Path(d, "index.html"), Path(d, "reg.json")
            page.write_text('<script>window.EVENTS_DATA = {"events": []};</script>', encoding="utf-8")
            registry.write_text(json.dumps([{"id": "reg-1", "title": self.BAD}]), encoding="utf-8")
            argv = ["x", "--html", str(page), "--registry", str(registry)]
            with mock.patch("sys.argv", argv), contextlib.redirect_stdout(io.StringIO()):
                publish_registered.main()
            html = page.read_text(encoding="utf-8")
            self.assertEqual(html.count("</script>"), 1)
            inline = json.JSONDecoder().raw_decode(html, html.index("{"))[0]
            self.assertEqual(inline["events"][0]["title"], self.BAD)


if __name__ == "__main__":
    unittest.main()
