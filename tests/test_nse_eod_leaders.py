import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "nse_eod"))
import leaders as Lm


def row(o, h, l, c, v=1000):
    return {"OpnPric": str(o), "HghPric": str(h), "LwPric": str(l), "ClsPric": str(c), "TtlTradgVol": str(v)}


def sessions(start, n):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def trend_bars(slope, n=300, start=100.0, last_jump=0.0):
    days = sessions(date(2025, 9, 1), n)
    bars = []
    for i, d in enumerate(days):
        c = start * (1 + slope) ** i
        if i == n - 1:
            c *= 1 + last_jump
        bars.append((d, (c, c * 1.01, c * 0.99, c, 1000)))
    return bars


class MetricTests(unittest.TestCase):
    def test_weekly_rsi_extremes(self):
        self.assertEqual(Lm.weekly_rsi(trend_bars(0.002)), 100.0)
        self.assertLess(Lm.weekly_rsi(trend_bars(-0.002)), 1.0)
        self.assertIsNone(Lm.weekly_rsi(trend_bars(0.002, n=40)))

    def test_pct_rank_ties(self):
        self.assertEqual(Lm._pct_rank([3, 1, 2, 2]), [1.0, 0.25, 0.625, 0.625])

    def test_metrics_need_a_year(self):
        self.assertIsNone(Lm.stock_metrics(trend_bars(0.001, n=200)))
        m = Lm.stock_metrics(trend_bars(0.001))
        self.assertAlmostEqual(m["mom_12_1"], 1.001 ** 231 - 1, places=6)
        self.assertGreater(m["near_52w_high"], 0.99)


class ScanTests(unittest.TestCase):
    def universe(self):
        # 60 trending stocks (S59 strongest) that dip 1% today; 25 weak stocks jump today (top gainers)
        bars = {f"S{i:02d}": trend_bars(0.0001 * i, last_jump=-0.01) for i in range(60)}
        bars.update({f"W{i:02d}": trend_bars(-0.0005, last_jump=0.05 + i / 1000) for i in range(25)})
        bars["JUMP"] = trend_bars(0.004, last_jump=0.15)       # strongest, but today's top gainer
        return bars

    def test_top_k_skips_gainers_and_excluded(self):
        bars = self.universe()
        asof = bars["S00"][-1][0]
        calls, table = Lm.scan_leaders(asof, bars, list(bars), True, exclude={"S59"})
        syms = [c["symbol"] for c in calls]
        self.assertNotIn("JUMP", syms)
        self.assertNotIn("S59", syms)
        self.assertEqual(syms[0], "S58")
        self.assertTrue(all(r["score"] >= Lm.LEADER_MIN_SCORE for r in table))
        self.assertLessEqual(len(calls), Lm.TOP_K)
        self.assertTrue(calls and calls[0]["no_orders_placed"])

    def test_market_filter_off_gives_no_calls(self):
        bars = self.universe()
        calls, table = Lm.scan_leaders(bars["S00"][-1][0], bars, list(bars), False)
        self.assertEqual(calls, [])
        self.assertTrue(table)

    def test_liquid_universe_excludes_funds(self):
        days = sessions(date(2026, 1, 5), 60)
        daily = [(d, {"BIG": (100, 9e9), "GOLDBEES": (60, 9e10), "SMALL": (100, 1e3)}) for d in days]
        self.assertEqual(Lm.liquid_universe(daily, size=1, exclude={"GOLDBEES"}), ["BIG"])


def call():
    return {"signal_id": "20261127-ABC-LEADER", "symbol": "ABC", "market_date": "2026-11-27", "reference_close": 100.0}


class TrackTests(unittest.TestCase):
    def test_fill_stop_and_time_exit(self):
        upd, still = Lm.track_leaders([{"signal": call()}], date(2026, 11, 30), {"ABC": row(101, 103, 100, 102)})
        self.assertEqual((still[0]["fill"], still[0]["stop"]), (101.0, 80.8))
        upd, _ = Lm.track_leaders(still, date(2026, 12, 1), {"ABC": row(95, 96, 80, 85)})
        self.assertEqual((upd[0]["status"], upd[0]["exit"]), ("STOPPED", 80.8))
        d, s = date(2026, 12, 1), still
        for _ in range(Lm.HOLD_SESSIONS - 1):
            upd, s = Lm.track_leaders(s, d, {"ABC": row(110, 111, 109, 110)})
            d += timedelta(days=1)
        self.assertTrue(upd[0]["status"].startswith("TIME EXIT"))
        self.assertEqual(upd[0]["held_sessions"], Lm.HOLD_SESSIONS)

    def test_split_rescales(self):
        _, still = Lm.track_leaders([{"signal": call()}], date(2026, 11, 30), {"ABC": row(100, 101, 99, 100)})
        upd, still = Lm.track_leaders(still, date(2026, 12, 1), {"ABC": row(50, 51, 49.5, 50.5)})
        self.assertEqual(upd[0]["status"], "OPEN")
        self.assertEqual(upd[0]["stop"], 40.0)


class RenderTests(unittest.TestCase):
    def test_paper_label_and_table(self):
        import runner
        c = Lm.leader_call(date(2026, 11, 27), {"symbol": "ABC", "score": .97, "mom_12_1": .8, "near_52w_high": .97,
                                                  "weekly_rsi": 71.0, "close": 100.0, "ret_1d": .01}, True)
        text = "\n".join(runner.render_leaders({"new_calls": [c], "reviews": [], "universe": 500},
                                               {"market_up": True}))
        self.assertIn("PAPER TRACKING ONLY", text)
        self.assertIn("| L1 | ABC |", text)


if __name__ == "__main__":
    unittest.main()
