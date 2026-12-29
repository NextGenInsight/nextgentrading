import unittest
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import Mock, patch

import main
from engine import book, decide, entry_ceiling, exit_plan


def fill(day, side="BUY", n=5, price=100, fee=1, ref="a"):
    return ("2026-12-" + day + " 10:00:00", "ABC", side, n, price, fee,
            ref, ref, "v", "101")


class TestDG(unittest.TestCase):
    stock = ("Y", 5, 25, D(12), 25)
    cfg = dict(fee=D(2), sell="Y", higher="Y", pause="N", limit=2,
               follow="Y", drop=D(".5"), tolerance=D(".1"), lower="Y",
               loss=100, orders=4, cap=10000, exposure=10000, buffer=D(5))

    def signal(self, b, px, **changes):
        bars = [(105, 101, 103), (103, 100, 101), (98, 96, 97), (99, 97, 98)]
        return decide(dict(self.cfg, **changes), self.stock, b, bars, D(px), D(px),
                      0, 10000, 0, 0, "2026-12-29 12:00:00")[0]

    def test_follow_and_overnight(self):
        for day in ("2026-12-24", "2026-12-28"):
            b = book([fill("24")], day)
            self.assertEqual(self.signal(b, "98"), "BUY")
            self.assertEqual(self.signal(b, "98.01"), "WAIT")

    def test_split_partial_and_flat(self):
        rows = [fill("24", n=2, price=97), fill("24", n=3, price=102),
                fill("28", "SELL", 1, 120, ref="b")]
        b = book(rows, "2026-12-29")
        self.assertEqual(entry_ceiling(b), 98)
        self.assertEqual(self.signal(b, "98.01"), "WAIT")
        self.assertIsNone(entry_ceiling(book(rows+[fill("29", "SELL", 4, 125, ref="c")],
                                             "2026-12-29")))

    def test_sessions_and_fees(self):
        b = book([fill("24")], "2026-12-29")
        j, api = Mock(), Mock()
        j.all.return_value = []
        api.cache = {"ABC": [None]}
        api.ib.reqHistoricalData.return_value = [
            SimpleNamespace(date=date(2026, 12, day)) for day in (24, 28, 29)]
        with patch("main.day", return_value="2026-12-28"):
            main.apply_age(j, api, "ABC", b)
            self.assertFalse(b["aged"])
        with patch("main.day", return_value="2026-12-29"):
            main.apply_age(j, api, "ABC", b)
            self.assertTrue(b["aged"])
        b["last"] = D(130)
        self.assertEqual(self.signal(b, "100.79"), "WAIT")
        self.assertEqual(self.signal(b, "100.80"), "SELL")
        self.assertEqual(self.signal(b, "100.80", sell="N"), "WAIT")
        self.assertEqual(exit_plan(b, self.stock, 2, D("100.8"))[:2], (5, 1))

    def test_fifo_and_cap(self):
        b = book([fill("23",price=110), fill("24",price=90,ref="b")], "2026-12-29")
        b["aged"] = True
        self.assertEqual(exit_plan(b, self.stock, 2, 101)[0], 10)
        self.assertEqual(exit_plan(b, ("Y",5,9,12,25), 2, 101)[0], 0)

    def test_partial_sale_resets_clock(self):
        b = book([fill("23"), fill("28","SELL",1,115,ref="x")], "2026-12-29")
        j, api = Mock(), Mock()
        j.all.return_value = []
        api.cache = {"ABC": [None]}
        api.ib.reqHistoricalData.return_value = []
        with patch("main.day", return_value="2026-12-29"):
            main.apply_age(j, api, "ABC", b)
        self.assertFalse(b["aged"])
        self.assertEqual(self.signal(b, "101"), "WAIT")
