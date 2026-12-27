"""The monitor curve, the per-bond spreads and the issuer spreads must use
the same KTB values, with copy rows dropped. Needs pandas and pyarrow, no
trade files: python3 test_dedup_curve.py"""
import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import pandas as pd

import build_bonds
import build_dashboard
import build_issuers

COLS = ["종목명", "잔존기간", "수익률", "거래대금", "hash", "numbering"]
# The worked example on github_pages/curve-method/, plus copies of a
# corporate trade. Without copies the 3Y median is 3.885, with them 3.870.
ROWS = [
    ("국고채권A", "021000", "3.870", "1,000,000", "k1", 1),
    ("국고채권A", "021000", "3.870", "1,000,000", "k1", 2),
    ("국고채권B", "030600", "3.900", "10,000", "k2", 1),
    ("국고채권A", "021000", "3.860", "5,000,000", "k3", 1),
    ("국고채권C", "040000", "3.930", "100,000", "k4", 1),
    ("국고채권D", "040001", "4.010", "1,000,000", "k5", 1),
    ("국고채권E", "030000", "0", "1,000,000", "k6", 1),
    ("가나전자1", "030000", "4.270", "100,000", "c1", 1),
    ("가나전자1", "030000", "4.270", "100,000", "c1", 2),
    ("가나전자1", "030000", "4.270", "100,000", "c2", 1),
    ("가나전자1", "030000", "4.270", "100,000", "c3", 1),
]


class Dedup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.path = os.path.join(self.dir, "result_today_20260101.xlsx.parquet")
        self.df = pd.DataFrame(ROWS, columns=COLS).assign(**{
            "신용등급": "AA-", "날짜": "20260101", "시간": "100000",
            "단가(원)": "1", "거래량": "1"})
        self.df.to_parquet(self.path)

    def curve(self):
        c = build_dashboard.process_file(self.path)[0]
        return {b: round(y, 4) for b, y in zip(c["bucket"], c["med"])}

    def test_chart_curve_drops_copies(self):
        self.assertEqual(self.curve(), {"3Y": 3.885, "5Y": 4.01})

    def test_bond_spread_matches_issuer_spread(self):
        iss, _ = build_issuers.process_file(self.path)
        self.assertEqual(iss["issuer"].tolist().count("가나전자"), 1)
        row = iss[iss["issuer"] == "가나전자"].iloc[0]
        with open(os.path.join(self.dir, "issuers.json"), "w") as f:
            json.dump({"meta": {"universe": ["가나전자"]}, "latest_table": []}, f)
        with mock.patch.object(build_bonds, "DATA", self.dir), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            build_bonds.main()
        with open(os.path.join(self.dir, "bonds.json")) as f:
            bond = json.load(f)["가나전자"][0]
        self.assertEqual((bond["spread"], bond["amt"]), (38.5, 300000))
        self.assertAlmostEqual(row["spread_bp"], bond["spread"])
        self.assertEqual(row["n"], 3)

    def test_file_without_hash_is_kept_whole(self):
        self.df.drop(columns=["hash"]).to_parquet(self.path)
        self.assertEqual(self.curve()["3Y"], 3.87)


if __name__ == "__main__":
    unittest.main()
