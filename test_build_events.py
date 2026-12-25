"""Checks for the event-card figures in build_events.py. Standard library
only and no trade files needed: python3 test_build_events.py"""
import contextlib
import io
import json
import os
import unittest

import build_events as be

DAYS = [f"202601{d:02d}" for d in range(1, 32)] + \
       [f"202602{d:02d}" for d in range(1, 29)]


class Span(unittest.TestCase):
    def test_event_day_with_data_is_on_neither_side(self):
        a, b = be.event_span({"window": "around", "center": "20260125"}, DAYS)
        self.assertEqual((DAYS[a - 1], DAYS[b]), ("20260124", "20260126"))

    def test_event_day_without_data_keeps_later_days_out_of_before(self):
        days = [d for d in DAYS if not "20260123" <= d <= "20260130"]
        a, b = be.event_span({"window": "around", "center": "20260125"}, days)
        self.assertEqual(a, b)
        self.assertEqual((days[a - 1], days[b]), ("20260122", "20260131"))

    def test_range_does_not_move_when_data_grows(self):
        ev = {"window": "range", "start_center": "20260125",
              "end_center": "20260128"}
        self.assertEqual(be.event_span(ev, DAYS),
                         be.event_span(ev, DAYS + ["20260301", "20260302"]))


class Compare(unittest.TestCase):
    def test_lone_jump_is_unusual_and_noise_is_not(self):
        arr = [10.0] * 200 + [50.0] * 200
        self.assertEqual(be.compare(arr, 200, 200)["read"], "unusual")
        wave = [10.0 if (i // 20) % 2 else 20.0 for i in range(400)]
        self.assertEqual(be.compare(wave, 200, 200)["read"], "usual")

    def test_too_few_days_gives_no_change(self):
        arr = [10.0] * 40 + [None] * 18 + [30.0] * 2
        c = be.compare(arr, 40, 40)
        self.assertEqual((c["read"], c["chg"], c["n_post"]), ("few", None, 2))

    def test_claim_against_data_stops_the_build(self):
        comps = {"bank": be.compare([10.0] * 60 + [50.0] * 60, 60, 60)}
        be.check_expect({"id": "x", "expect": {"bank": "wider"}}, comps)
        with self.assertRaises(AssertionError):
            be.check_expect({"id": "x", "expect": {"bank": "flat"}}, comps)


class Gaps(unittest.TestCase):
    def test_hole_breaks_the_line_and_a_holiday_does_not(self):
        days, s = be.break_gaps(["20261020", "20261112"], {"m": [1, 2]})
        self.assertEqual((days, s["m"]),
                         (["20261020", "20261021", "20261112"], [1, None, 2]))
        self.assertEqual(be.break_gaps(["20260213", "20260219"],
                                       {"m": [1, 2]})[1]["m"], [1, 2])
        self.assertEqual(be.data_gap(["20261020", "20261112"]),
                         ("2026-10-21", "2026-11-11"))


class CommittedCards(unittest.TestCase):
    """The committed cards must say what the committed series says."""

    def test_cards_match_series(self):
        series = json.load(open(be.SERIES_PATH))
        analysis = json.load(open(be.ANALYSIS_PATH))
        dates = sorted(series)
        for ev in be.EVENTS:
            with self.subTest(ev["id"]):
                facts, comps, _ = be.card_facts(ev, dates, series, analysis)
                ev = be.fit_text(ev, facts)
                be.check_expect(ev, comps)
                with open(os.path.join(be.EVENTS_DATA_DIR,
                                       ev["id"] + ".json"),
                          encoding="utf-8") as f:
                    card = json.load(f)
                self.assertEqual(card["verdict"],
                                 ev["verdict_qual"].format_map(facts))
                self.assertEqual(card["stats"],
                                 be.card_stats(ev, dates, series, comps)[0])
                self.assertNotIn("{", json.dumps(
                    [card[k] for k in card if k.startswith(
                        ("verdict", "stats", "note", "chart_desc"))]))

    def test_page_searches_the_words_on_the_cards(self):
        with open(os.path.join(be.DATA, "github_pages", "index.html"),
                  encoding="utf-8") as f:
            html = f.read()
        start = html.index("{", html.index("EVENTS_DATA = "))
        inline = {e["id"]: e for e in
                  json.JSONDecoder().raw_decode(html, start)[0]["events"]}
        for ev in be.EVENTS:
            card = be.published_card(ev["id"])
            self.assertEqual(inline[ev["id"]], be.event_meta(card))
        for word, card_id in (("건설", "jr-default"), ("타리츠", "jr-default"),
                              ("정책금융", "kofr-loans"), ("sbs", "joongang")):
            self.assertIn(word, inline[card_id]["search"])


class NewData(unittest.TestCase):
    """Cards must survive the trade days that a nightly build adds."""

    def setUp(self):
        with open(be.SERIES_PATH) as f:
            self.series = json.load(f)
        with open(be.ANALYSIS_PATH) as f:
            self.analysis = json.load(f)
        self.kofr = next(e for e in be.EVENTS if e["id"] == "kofr-loans")

    def facts(self, series):
        return be.card_facts(self.kofr, sorted(series), series, self.analysis)

    def texts(self, series):
        facts = self.facts(series)[0]
        ev = be.fit_text(self.kofr, facts)
        return [ev[k].format_map(facts) for k in
                ("verdict_qual", "verdict_en", "chart_desc", "chart_desc_en")]

    def test_one_recrawled_day_leaves_the_rest_of_the_hole(self):
        day = dict(self.series["20261020"])
        for text in self.texts({**self.series, "20261028": day}):
            self.assertIn("2026-10-29", text)
            self.assertIn("2026-11-11", text)

    def test_filled_hole_is_no_longer_mentioned(self):
        days = [f"202610{d}" for d in range(21, 32)] + \
               [f"202611{d:02d}" for d in range(1, 12)]
        day = dict(self.series["20261112"])
        for text in self.texts({**self.series, **{d: day for d in days}}):
            self.assertNotIn("2026-1", text)

    def test_event_without_later_days_shows_only_the_days_before(self):
        series = {d: v for d, v in self.series.items() if d <= "20261020"}
        facts, comps, _ = self.facts(series)
        self.assertEqual(facts["market"], "37.4bp")
        for text in be.card_stats(self.kofr, sorted(series), series, comps):
            self.assertIn("37.4bp", text)
            self.assertIn("2026-10-20", text)
            self.assertNotIn("None", text)
            self.assertNotIn("→", text)

    def test_stale_claim_keeps_the_published_card(self):
        # Banks back at about their level before the launch: no longer wider.
        last = self.series["20261126"]
        series = {**self.series, **{f"202612{d:02d}": {**last, "bank": 34.0}
                                    for d in range(1, 10)}}
        comps = self.facts(series)[1]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            kept = be.card_to_keep(self.kofr, comps, from_cache=False)
        self.assertEqual(kept, be.published_card("kofr-loans"))
        self.assertIn("kofr-loans", err.getvalue())
        with self.assertRaises(AssertionError):
            be.card_to_keep(self.kofr, comps, from_cache=True)
        with self.assertRaises(AssertionError):  # new card, nothing to keep
            be.card_to_keep({**self.kofr, "id": "new"}, comps, False)


if __name__ == "__main__":
    unittest.main()
