import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "nse_eod"))
import positional as P
from data import history_session
from technicals import adjust_corporate_actions


def row(o, h, l, c, v=1000):
    return {"OpnPric": str(o), "HghPric": str(h), "LwPric": str(l), "ClsPric": str(c), "TtlTradgVol": str(v)}


def sessions(start, n):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def flat_then_breakout(weeks=56, breakout_close=110.0, breakout_vol=3000):
    """56 flat weeks around 100 (high 101), then a breakout week ending on a Friday."""
    days = sessions(date(2025, 9, 1), weeks * 5 + 5)
    bars = [(d, P.bar(row(100, 101, 99, 100))) for d in days[:-5]]
    for i, d in enumerate(days[-5:]):
        c = 102 + i * 2 if i < 4 else breakout_close
        bars.append((d, P.bar(row(c - 1, c + 0.5, 99.5 if i == 0 else c - 2, c, breakout_vol))))
    return bars


class WeeklyBarsTests(unittest.TestCase):
    def test_iso_week_aggregation(self):
        days = sessions(date(2026, 11, 2), 7)            # Mon 2 Nov .. Tue 10 Nov
        bars = [(d, (10, 12 + i, 9 - i * .1, 11 + i, 100)) for i, d in enumerate(days)]
        w = P.weekly_bars(bars)
        self.assertEqual(len(w), 2)
        self.assertEqual(w[0]["h"], 16)
        self.assertEqual(w[0]["c"], 15)
        self.assertEqual(w[0]["v"], 500)
        self.assertEqual(w[0]["end"], date(2026, 11, 6))

    def test_week_end_respects_holidays(self):
        self.assertTrue(P.is_week_end(date(2026, 11, 27), history_session))   # Friday
        self.assertFalse(P.is_week_end(date(2026, 11, 25), history_session))  # Wednesday
        self.assertTrue(P.is_week_end(date(2026, 4, 2), history_session))     # Good Friday holiday next


class SetupTests(unittest.TestCase):
    def test_breakout_with_volume_and_market_up(self):
        bars = flat_then_breakout()
        s = P.weekly_setup("ABC", bars, bars[-1][0], True)
        self.assertIsNotNone(s)
        self.assertEqual(s["week_low"], 99.5)
        self.assertAlmostEqual(s["prior_52w_high"], 101)
        self.assertGreaterEqual(s["weekly_rvol"], 1.5)

    def test_no_setup_without_volume_market_or_breakout(self):
        bars = flat_then_breakout(breakout_vol=200)
        self.assertIsNone(P.weekly_setup("ABC", bars, bars[-1][0], True))
        bars = flat_then_breakout()
        self.assertIsNone(P.weekly_setup("ABC", bars, bars[-1][0], False))
        bars = flat_then_breakout(breakout_close=100.5)
        self.assertIsNone(P.weekly_setup("ABC", bars, bars[-1][0], True))

    def test_needs_a_year_of_weeks(self):
        bars = flat_then_breakout(weeks=30)
        self.assertIsNone(P.weekly_setup("ABC", bars, bars[-1][0], True))

    def test_market_filter(self):
        rising = [(date(2026, 1, 1) + timedelta(days=i), 1 + i / 1000) for i in range(120)]
        falling = [(d, 2 - lv) for d, lv in rising]
        self.assertTrue(P.market_uptrend(rising)[0])
        self.assertFalse(P.market_uptrend(falling)[0])
        self.assertIsNone(P.market_uptrend(rising[:50])[0])

    def test_scan_skips_busy_symbols_and_returns_contexts(self):
        bars = flat_then_breakout()
        dated = {"ABC": [(d, row(*b[:4], b[4])) for d, b in bars]}
        # gently rising market so the filter is on
        dated["MKT"] = [(d, row(100 + i * .1, 100.5 + i * .1, 99.5 + i * .1, 100 + i * .1)) for i, (d, _) in enumerate(bars)]
        asof = bars[-1][0]
        levels = [(d, 1 + i / 1000) for i, (d, _) in enumerate(bars)]
        setups, market, ctx = P.scan_setups(asof, dated, adjust_corporate_actions, levels)
        self.assertTrue(market["market_up"])
        self.assertEqual([s["symbol"] for s in setups], ["ABC"])
        self.assertIn("ABC", ctx)
        setups, _, _ = P.scan_setups(asof, dated, adjust_corporate_actions, levels, exclude={"ABC"})
        self.assertEqual(setups, [])
        down = [(d, 2 - lv) for d, lv in levels]
        setups, market, _ = P.scan_setups(asof, dated, adjust_corporate_actions, down)
        self.assertEqual((setups, market["market_up"]), ([], False))

    def test_market_index_is_point_in_time(self):
        days = sessions(date(2026, 1, 5), 60)
        # LATE is illiquid until day 50, then huge value: it must not affect earlier levels.
        daily = [(d, {"A": (100 + i, 1e3), "B": (100, 1e3),
                      **({"LATE": (100 * (1 + i), 1e9)} if i >= 50 else {})}) for i, d in enumerate(days)]
        lv = P.market_index_pit(daily, top_n=1, min_value_sessions=3)
        early = dict(lv)[days[49]]
        lv2 = P.market_index_pit(daily[:50], top_n=1, min_value_sessions=3)
        self.assertAlmostEqual(dict(lv2)[days[49]], early)


def setup(**kw):
    s = {"symbol": "ABC", "setup_week_end": "2026-11-20", "week_high": 110.0, "week_low": 100.0,
         "week_close": 109.0, "prior_52w_high": 105.0, "weekly_rvol": 2.0, "atr14": 3.0, "sessions_checked": 0}
    s.update(kw)
    return s


class ConfirmTests(unittest.TestCase):
    def test_close_above_week_high_issues_call(self):
        calls, waiting, upd = P.confirm_setups([setup()], date(2026, 11, 23), {"ABC": row(109, 112, 108, 111)}, {"ABC": 3.0})
        self.assertEqual(len(calls), 1)
        c = calls[0]
        self.assertAlmostEqual(c["stop_loss"], 99.7)
        self.assertAlmostEqual(c["target_reference"], round(111 + 3 * (111 - 99.7), 2))
        self.assertEqual(c["gap_skip_level"], 113.3)    # 12% stop cap binds before +1 ATR
        self.assertEqual(waiting, [])
        self.assertTrue(c["no_orders_placed"])

    def test_close_below_week_low_cancels_and_expiry(self):
        _, waiting, upd = P.confirm_setups([setup()], date(2026, 11, 23), {"ABC": row(101, 102, 98, 99)}, {})
        self.assertEqual(waiting, [])
        self.assertIn("CANCELLED", upd[0]["status"])
        _, waiting, upd = P.confirm_setups([setup(sessions_checked=4)], date(2026, 11, 27), {"ABC": row(105, 106, 104, 105)}, {})
        self.assertIn("EXPIRED", upd[0]["status"])
        _, waiting, _ = P.confirm_setups([setup()], date(2026, 11, 23), {"ABC": row(105, 106, 104, 105)}, {})
        self.assertEqual(waiting[0]["sessions_checked"], 1)

    def test_wide_stop_is_skipped(self):
        calls, _, upd = P.confirm_setups([setup(week_low=80.0)], date(2026, 11, 23), {"ABC": row(109, 112, 108, 111)}, {"ABC": 3.0})
        self.assertEqual(calls, [])
        self.assertIn("SKIPPED", upd[0]["status"])

    def test_same_day_rerun_does_not_count(self):
        s = setup(last_checked="2026-11-23", sessions_checked=1)
        calls, waiting, upd = P.confirm_setups([s], date(2026, 11, 23), {"ABC": row(109, 112, 108, 111)}, {})
        self.assertEqual((calls, upd, waiting[0]["sessions_checked"]), ([], [], 1))


def issued():
    call, _ = P.positional_call(setup(), date(2026, 11, 23), 111.0, 3.0)
    return [{"signal": call}]


class TrackTests(unittest.TestCase):
    def test_fill_then_target(self):
        upd, still = P.track_calls(issued(), date(2026, 11, 24), {"ABC": row(112, 113, 111, 112.5)})
        self.assertEqual(upd[0]["status"], "OPEN")
        self.assertEqual(still[0]["fill"], 112)
        self.assertAlmostEqual(still[0]["target"], round(112 + 3 * (112 - 99.7), 2))
        upd, still = P.track_calls(still, date(2026, 11, 25), {"ABC": row(125, 141, 124, 140)})
        self.assertEqual(upd[0]["status"], "OPEN")
        upd, still = P.track_calls(still, date(2026, 11, 26), {"ABC": row(150, 152, 149, 151)})
        self.assertEqual(upd[0]["status"], "TARGET HIT")
        self.assertEqual(upd[0]["exit"], 150)          # gapped above target (148.9): exit at open
        self.assertEqual(still, [])

    def test_stop_first_and_gap_through_stop(self):
        _, still = P.track_calls(issued(), date(2026, 11, 24), {"ABC": row(112, 113, 111, 112.5)})
        upd, _ = P.track_calls(still, date(2026, 11, 25), {"ABC": row(110, 160, 95, 120)})
        self.assertEqual((upd[0]["status"], upd[0]["exit"]), ("STOPPED", 99.7))
        upd, _ = P.track_calls(still, date(2026, 11, 25), {"ABC": row(95, 96, 90, 92)})
        self.assertTrue(upd[0]["status"].startswith("STOPPED (gap"))
        self.assertEqual(upd[0]["exit"], 95)

    def test_entry_rule_skips_big_gap(self):
        upd, still = P.track_calls(issued(), date(2026, 11, 24), {"ABC": row(115, 116, 114, 115)})
        self.assertIn("NOT ENTERED", upd[0]["status"])
        self.assertEqual(still, [])

    def test_split_during_hold_is_rescaled_not_stopped(self):
        _, still = P.track_calls(issued(), date(2026, 11, 24), {"ABC": row(112, 113, 111, 112.5)})
        upd, still = P.track_calls(still, date(2026, 11, 25), {"ABC": row(56.5, 57, 56, 56.8)})  # 1:1 bonus
        self.assertEqual(upd[0]["status"], "OPEN")
        self.assertAlmostEqual(upd[0]["stop"], round(99.7 * .5, 2))
        self.assertAlmostEqual(upd[0]["fill"], 56.0)

    def test_unclean_gap_ends_tracking_at_last_close(self):
        _, still = P.track_calls(issued(), date(2026, 11, 24), {"ABC": row(112, 113, 111, 112.5)})
        upd, still = P.track_calls(still, date(2026, 11, 25), {"ABC": row(70, 71, 69, 70)})       # demerger-like
        self.assertTrue(upd[0]["status"].startswith("TRACKING ENDED"))
        self.assertEqual(upd[0]["exit"], 112.5)
        self.assertEqual(still, [])

    def test_sessions_without_a_bar_still_count(self):
        _, still = P.track_calls(issued(), date(2026, 11, 24), {"ABC": row(112, 113, 111, 112.5)})
        _, still = P.track_calls(still, date(2026, 11, 25), {})
        self.assertEqual(still[0]["held"], 2)
        _, waiting, _ = P.confirm_setups([setup(sessions_checked=3)], date(2026, 11, 26), {}, {})
        self.assertEqual(waiting[0]["sessions_checked"], 4)
        _, waiting, upd = P.confirm_setups(waiting, date(2026, 11, 27), {}, {})
        self.assertIn("EXPIRED", upd[0]["status"])

    def test_time_exit_after_40_sessions(self):
        _, still = P.track_calls(issued(), date(2026, 11, 24), {"ABC": row(112, 113, 111, 112.5)})
        d = date(2026, 11, 24)
        for _ in range(P.MAX_HOLD_SESSIONS - 1):
            d += timedelta(days=1)
            upd, still = P.track_calls(still, d, {"ABC": row(113, 114, 112, 113)})
        self.assertTrue(upd[0]["status"].startswith("TIME EXIT"))
        self.assertEqual(upd[0]["held_sessions"], P.MAX_HOLD_SESSIONS)


class AlignmentTests(unittest.TestCase):
    def test_alignment(self):
        up = {"sma30w": 100, "sma30w_4w_ago": 95}
        self.assertEqual(P.weekly_alignment("LONG", 110, up), "WITH WEEKLY TREND")
        self.assertEqual(P.weekly_alignment("SHORT", 110, up), "AGAINST WEEKLY TREND")
        self.assertEqual(P.weekly_alignment("LONG", 90, up), "WEEKLY TREND FLAT/MIXED")
        self.assertIsNone(P.weekly_alignment("LONG", 90, None))


class RunnerIntegrationTests(unittest.TestCase):
    def test_midweek_run_does_not_fetch_long_history(self):
        import runner
        prev = {"positional_watch": [setup()], "positional_active": []}
        with patch("runner.extend_cash_history") as ext:
            out = runner.run_positional(prev, date(2026, 11, 25), [], [], {}, {"ABC": row(109, 112, 108, 111)},
                                        {"ABC": {"tech": {"atr14": 3.0}}}, {}, [])
        ext.assert_not_called()
        self.assertEqual(len(out["new_calls"]), 1)
        text = "\n".join(runner.render_positional(out))
        self.assertIn("P1. ABC", text)
        self.assertIn("not realised P&L", text)

    def test_failure_is_reported_not_raised(self):
        import runner
        errors = []
        prev = {"positional_watch": [{"broken": True}], "positional_active": []}
        out = runner.run_positional(prev, date(2026, 11, 25), [], [], {}, {}, {}, {}, errors)
        self.assertTrue(errors and errors[0].startswith("Positional scan skipped"))
        self.assertEqual(out["watch"], [{"broken": True}])


if __name__ == "__main__":
    unittest.main()
