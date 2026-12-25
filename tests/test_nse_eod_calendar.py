"""NSE trading calendar: 2027 holidays and special sessions.

Source: NSE/CMTR/78111 and NSE/FAOP/78112 (22 Dec 2026).
"""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "nse_eod"))
from data import (NSE_HOLIDAYS, NSE_HOLIDAYS_2026, NSE_HOLIDAYS_2027,
                  NSE_SPECIAL_SESSIONS, history_session, market_closure)


class Calendar2027Tests(unittest.TestCase):
    def test_2027_weekday_holidays_from_official_circulars(self):
        self.assertEqual(len(NSE_HOLIDAYS_2027), 10)
        self.assertEqual(market_closure(date(2027, 1, 26)), "Republic Day")
        self.assertEqual(market_closure(date(2027, 3, 10)), "Id-Ul-Fitr (Ramadan Eid)")
        self.assertEqual(market_closure(date(2027, 3, 22)), "Holi")
        self.assertEqual(market_closure(date(2027, 3, 26)), "Good Friday")
        self.assertEqual(market_closure(date(2027, 4, 15)), "Shri Ram Navami")
        self.assertEqual(market_closure(date(2027, 6, 16)), "Muharram")
        self.assertEqual(market_closure(date(2027, 10, 29)), "Diwali Laxmi Pujan")

    def test_every_2027_holiday_is_a_weekday_closure(self):
        for day in NSE_HOLIDAYS_2027:
            self.assertLess(day.weekday(), 5, day)
            self.assertIsNotNone(market_closure(day))
            self.assertEqual(day.year, 2027)

    def test_normal_2027_trading_days_are_open(self):
        for day in (date(2027, 1, 4),    # first Monday of 2027
                    date(2027, 2, 1),    # Union Budget day falls on a Monday
                    date(2027, 3, 23),   # day after Holi
                    date(2027, 10, 28)): # day before Diwali Laxmi Pujan
            self.assertIsNone(market_closure(day), day)
            self.assertTrue(history_session(day), day)

    def test_2027_weekend_holidays_are_closed_by_weekend_rule(self):
        for day in (date(2027, 8, 15), date(2027, 10, 2), date(2027, 12, 25)):
            self.assertIsNotNone(market_closure(day))
            self.assertNotIn(day, NSE_HOLIDAYS_2027)
            self.assertFalse(history_session(day))

    def test_both_years_are_consulted(self):
        self.assertEqual(market_closure(date(2026, 12, 25)), "Christmas")
        self.assertEqual(market_closure(date(2027, 1, 26)), "Republic Day")
        self.assertEqual(len(NSE_HOLIDAYS), len(NSE_HOLIDAYS_2026) + len(NSE_HOLIDAYS_2027))

    def test_2027_muhurat_session_kept_in_history_but_not_scanned(self):
        muhurat = date(2027, 10, 29)
        self.assertIn(muhurat, NSE_SPECIAL_SESSIONS)
        self.assertIsNotNone(market_closure(muhurat))  # no regular scheduled scan
        self.assertTrue(history_session(muhurat))      # archive belongs in price history
        self.assertFalse(history_session(date(2027, 4, 14)))  # ordinary listed holiday


if __name__ == "__main__":
    unittest.main()
