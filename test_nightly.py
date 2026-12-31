"""The R2 store, the fetch from the file server and the check before a
deployment, against an in-memory bucket and a local file server. Needs pandas,
pyarrow and boto3, no network: python3 test_nightly.py"""
import contextlib
import hashlib
import http.server
import importlib.util
import io
import json
import os
import tempfile
import threading
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import pandas as pd
import requests
from botocore.exceptions import ClientError

import fetch_trades
import nightly_build
import pages_deploy
import r2_store


class NoSuchKey(Exception):
    pass


class FakeClient:
    """The few S3 calls that Store makes. locked mimics a bucket lock."""

    exceptions = type("E", (), {"NoSuchKey": NoSuchKey})

    def __init__(self, locked=()):
        self.objects, self.locked = {}, tuple(locked)

    def put_object(self, Bucket, Key, Body, IfNoneMatch=None):
        if Key in self.objects:
            if self.locked and Key.startswith(self.locked):
                raise ClientError({"Error": {"Code": "ObjectLockedByBucketPolicy"}}, "PutObject")
            if IfNoneMatch == "*":
                raise ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
        self.objects[Key] = Body
        return {"ETag": f'"{hashlib.md5(Body).hexdigest()}"'}

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise NoSuchKey(Key)
        return {"Body": io.BytesIO(self.objects[Key])}

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)

    def get_paginator(self, _name):
        return self

    def paginate(self, Bucket, Prefix):
        yield {"Contents": [
            {"Key": k, "Size": len(v), "ETag": f'"{hashlib.md5(v).hexdigest()}"'}
            for k, v in sorted(self.objects.items()) if k.startswith(Prefix)]}


def quiet(fn, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        return fn(*args), out.getvalue()


def parquet(value):
    buf = io.BytesIO()
    pd.DataFrame({"종목명": [value]}).to_parquet(buf)
    return buf.getvalue()


class StoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.client = FakeClient()
        self.store = r2_store.Store(self.client, "b")

    def data_folder(self):
        src = self.dir / "src"
        (src / "freesis" / "data").mkdir(parents=True)
        (src / "result_today_20261020.xlsx.parquet").write_bytes(b"t1")
        (src / "result_today_20261021.xlsx.parquet").write_bytes(b"t2")
        (src / "kofia_bis_bond_issue_20261020.csv.parquet").write_bytes(b"i1")
        (src / "kofia_bis_bond_issue_20261021.csv.parquet").write_bytes(b"i2")
        (src / ".ratings_state.json").write_bytes(b"{}")
        (src / "freesis" / "data" / "trade_status.parquet").write_bytes(b"f")
        (src / "notes.txt").write_bytes(b"private")
        return src

    def test_upload_takes_only_known_files_and_can_run_again(self):
        src = self.data_folder()
        code, _ = quiet(r2_store.upload, self.store, src, True)
        self.assertEqual((code, self.client.objects), (0, {}))
        self.assertEqual(quiet(r2_store.upload, self.store, src, False)[0], 0)
        self.assertEqual(len(self.client.objects), 6)
        self.assertNotIn(b"private", self.client.objects.values())
        code, out = quiet(r2_store.upload, self.store, src, False)
        self.assertEqual(code, 0)
        self.assertIn("written: 0, already there: 6", out)

    def test_upload_never_replaces_different_content(self):
        key = "raw/trades/result_today_20261020.xlsx.parquet"
        self.client.objects[key] = b"other"
        code, out = quiet(r2_store.upload, self.store, self.data_folder(), False)
        self.assertEqual(code, 1)
        self.assertIn(key, out)
        self.assertEqual(self.client.objects[key], b"other")

    def test_put_without_overwrite(self):
        for locked in ((), ("raw/",)):
            store = r2_store.Store(FakeClient(locked), "b")
            self.assertTrue(store.put("raw/a", b"1", overwrite=False))
            self.assertFalse(store.put("raw/a", b"1", overwrite=False))
            with self.assertRaises(r2_store.Conflict):
                store.put("raw/a", b"2", overwrite=False)

    def test_a_lock_on_the_whole_bucket_is_named(self):
        self.store.check_state_writable()
        r2_store.Store(FakeClient(("raw/",)), "b").check_state_writable()
        with self.assertRaises(SystemExit) as stop:
            r2_store.Store(FakeClient(("",)), "b").check_state_writable()
        self.assertIn("raw/", str(stop.exception))

    def test_pull_restores_the_folder_with_the_newest_issue_file(self):
        quiet(r2_store.upload, self.store, self.data_folder(), False)
        dst = self.dir / "dst"
        quiet(r2_store.pull, self.store, dst)
        got = sorted(p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file())
        self.assertEqual(got, [
            ".ratings_state.json", "freesis/data/trade_status.parquet",
            "kofia_bis_bond_issue_20261021.csv.parquet",
            "result_today_20261020.xlsx.parquet",
            "result_today_20261021.xlsx.parquet"])

    def test_push_state_keeps_30_days_of_copies(self):
        src = self.data_folder()
        for old in ("2026-11-26", "2026-11-27"):
            self.client.objects[f"state-history/{old}/x"] = b"x"
        quiet(r2_store.push_state, self.store, src, date(2026, 12, 27))
        self.assertEqual(sorted(self.client.objects), [
            "state-history/2026-11-27/x",
            "state-history/2026-12-27/.ratings_state.json",
            "state-history/2026-12-27/freesis/trade_status.parquet",
            "state/.ratings_state.json", "state/freesis/trade_status.parquet"])

    def test_push_build_mirrors_and_leaves_raw_alone(self):
        (self.dir / "github_pages").mkdir()
        (self.dir / "github_pages" / "index.html").write_bytes(b"new")
        self.client.objects.update({"build/site/old.html": b"x", "raw/trades/a": b"x"})
        quiet(r2_store.push_build, self.store, self.dir)
        self.assertEqual(sorted(self.client.objects), ["build/site/index.html", "raw/trades/a"])


class Handler(http.server.BaseHTTPRequestHandler):
    files = {}

    def do_GET(self):
        if self.path == "/":
            body = "".join(f'<a href="/download/{n}">x</a>' for n in self.files).encode()
        else:
            body = self.files.get(self.path.rsplit("/", 1)[1])
        if body is None:
            self.send_error(500)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class FetchTest(unittest.TestCase):
    def setUp(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        for patch in (
                mock.patch.object(fetch_trades, "SERVER", f"http://127.0.0.1:{server.server_port}"),
                mock.patch.object(fetch_trades, "GAP_SECONDS", 0),
                mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"})):
            patch.start()
            self.addCleanup(patch.stop)
        self.client = FakeClient()
        self.store = r2_store.Store(self.client, "b")

    def fetch(self, files, minutes=5):
        Handler.files = files
        return quiet(fetch_trades.fetch, self.store, minutes)

    def raw(self):
        return [k for k in sorted(self.client.objects) if k.startswith("raw/")]

    def test_converts_stores_and_does_not_fetch_again(self):
        files = {
            "result_today_20261020.xlsx": "종목명,hash\n가,001\n".encode(),
            "result_today_20261021.xlsx": "종목명,hash\n가,001\n".encode(),  # a repeat
            "result_today_20261022.xlsx.parquet": parquet("나"),
            "kofia_bis_bond_issue_20261022.csv": "종목명\n다\n".encode(),
            "passwords.txt": b"x"}
        (code, backlog), out = self.fetch(files)
        self.assertEqual((code, backlog), (0, 0))
        self.assertIn("DUP result_today_20261021", out)
        self.assertEqual(self.raw(), [
            "raw/issues/kofia_bis_bond_issue_20261022.csv.parquet",
            "raw/trades/result_today_20261020.xlsx.parquet",
            "raw/trades/result_today_20261022.xlsx.parquet"])
        df = pd.read_parquet(io.BytesIO(
            self.client.objects["raw/trades/result_today_20261020.xlsx.parquet"]))
        self.assertEqual(df["hash"].tolist(), ["001"])
        self.assertIn("0 are new", self.fetch(files)[1])

    def test_excel_file(self):
        buf = io.BytesIO()
        pd.DataFrame({"잔존기간": ["021000"]}).to_excel(buf, index=False)
        body = fetch_trades.to_parquet(buf.getvalue(), "result_today_20261020.xlsx")
        self.assertEqual(pd.read_parquet(io.BytesIO(body))["잔존기간"].tolist(), ["021000"])

    def test_broken_file_does_not_hold_the_others_back(self):
        (code, backlog), _ = self.fetch({
            "result_today_20261020.xlsx.parquet": b"not parquet",
            "result_today_20261021.xlsx": None,
            "result_today_20261022.xlsx.parquet": parquet("나")})
        self.assertEqual((code, backlog), (0, 0))
        self.assertEqual(self.raw(), ["raw/trades/result_today_20261022.xlsx.parquet"])

    def test_counts_what_it_did_not_get_to(self):
        files = {f"result_today_2026102{i}.xlsx.parquet": parquet(str(i)) for i in range(3)}
        self.assertEqual(self.fetch(files, minutes=-1)[0], (0, 3))
        down = {f"result_today_202610{i}.xlsx": None for i in range(10, 17)}
        self.assertEqual(self.fetch(down)[0], (0, 2))

    def test_server_without_files_is_reported(self):
        self.assertEqual(self.fetch({})[0], (3, 0))

    def test_report_names_days_that_only_the_live_site_has(self):
        Handler.files = {"result_today_20261020.xlsx": b"x"}
        with mock.patch.object(fetch_trades, "site_dates",
                               return_value={"20261020", "20261112"}):
            code, out = quiet(fetch_trades.report, self.store)
        self.assertEqual(code, 0)
        self.assertIn("in neither the server nor the bucket: 1 20261112", out)


class LiveCopyTest(unittest.TestCase):
    def test_takes_the_file_and_refuses_the_main_page(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(nightly_build, "PAGES", Path(tmp)), \
                mock.patch.object(nightly_build, "http_get") as get:
            get.return_value = b"<html>the main page</html>"
            with self.assertRaises(RuntimeError):
                nightly_build.from_live_site("market_data.js")
            self.assertFalse((Path(tmp) / "market_data.js").exists())
            get.return_value = b"window.MARKET = {};"
            quiet(nightly_build.from_live_site, "market_data.js")
            self.assertEqual((Path(tmp) / "market_data.js").read_bytes(), get.return_value)


class FreesisTest(unittest.TestCase):
    """About half of the new connections to FreeSIS fail from abroad."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "fetch_freesis", Path(__file__).parent / "freesis" / "fetch_freesis.py")
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mod.RAW_DIR = tmp.name
        for patch in (mock.patch.object(self.mod.time, "sleep"),
                      mock.patch.object(self.mod.SESSION, "post")):
            self.post = patch.start()
            self.addCleanup(patch.stop)

    def answer(self, rows=None):
        res = mock.Mock(status_code=200, headers={}, content=b"x", text="blocked")
        res.json.side_effect = ValueError if rows is None else None
        res.json.return_value = {"ds1": rows}
        return res

    def test_tries_again_after_a_failed_connection_and_a_page_without_data(self):
        self.post.side_effect = [requests.ConnectionError("reset"), self.answer(),
                                 self.answer([{"TMPV1": "a"}])]
        self.assertEqual(quiet(self.mod.fetch, "X", "20261224")[0], [{"TMPV1": "a"}])

    def test_stops_at_the_first_day_it_cannot_fetch(self):
        self.post.side_effect = [self.answer([{"TMPV1": "a"}])] + [
            requests.ConnectionError("reset")] * self.mod.TRIES
        days = [date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23)]
        (df, _), _ = quiet(self.mod.collect_final_yields, days)
        self.assertEqual(list(df["date"]), ["20261221"])
        self.assertEqual(len(self.mod.FAILED), 1)


class PreviewTest(unittest.TestCase):
    def test_leaves_the_live_site_and_the_worker_alone(self):
        env = {"CLOUDFLARE_API_TOKEN": "t", "CLOUDFLARE_ACCOUNT_ID": "a"}
        with mock.patch.dict(os.environ, env), \
                mock.patch("pages_deploy.missing_files", return_value={}), \
                mock.patch("pages_deploy.deploy", return_value=0) as deploy:
            quiet(pages_deploy.main, ["--from-repo", "--preview"])
        files, worker = deploy.call_args[0][1:]
        self.assertIn("/bond-credit-monitor/index.html", files)
        self.assertTrue(all(f.startswith("/bond-credit-monitor/") for f in files))
        self.assertIsNone(worker)
        self.assertEqual(deploy.call_args[1], {"branch": "preview"})


class CheckTest(unittest.TestCase):
    def test_runs_against_the_live_site(self):
        index = {"dates": ["20261229", "20261230"], "issuers": {"a": 1}}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(nightly_build, "PAGES", Path(tmp)), \
                mock.patch.object(nightly_build, "http_get") as get:
            (Path(tmp) / "monitor").mkdir()
            (Path(tmp) / "analysis-index.json").write_text(json.dumps(index))
            for built, code in (("20261230", 0), ("20261229", 1)):
                (Path(tmp) / "monitor" / "data.js").write_text(f'{{"last_date": "{built}"}}')
                get.side_effect = [json.dumps(index).encode(), b'{"last_date": "20261230"}']
                self.assertEqual(quiet(nightly_build.main, ["check"])[0], code)

    def test_lost_history_stops_the_deployment(self):
        live = {"dates": ["20261020", "20261112"], "issuers": dict.fromkeys("abcdefghij")}
        self.assertEqual(nightly_build.problems(live, live, "20261112", "20261112"), [])
        new = {"dates": ["20261020", "20261113"], "issuers": {"a": 1}}
        found = nightly_build.problems(new, live, "20261020", "20261112")
        self.assertEqual(len(found), 3)
        self.assertIn("20261112", found[0])


if __name__ == "__main__":
    unittest.main()
