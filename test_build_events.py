"""Checks for the event-card figures in build_events.py. Standard library
only and no trade files needed: python3 test_build_events.py"""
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


if __name__ == "__main__":
    unittest.main()
