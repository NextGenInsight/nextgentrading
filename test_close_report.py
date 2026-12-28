from unittest import TestCase
from unittest.mock import patch, Mock
from datetime import date, datetime
import os
import sqlite3
from close_report import url, section, tick, due, ET
from journal import Journal


class Report(TestCase):
    def test_trades(self):
        j = Journal(":memory:", "mock")
        self.addCleanup(j.db.close)
        for t, side, n, price, ref in [
            ("24", "BUY", 3, 90, "old"),
            ("28", "BUY", 1, 100, "b"),
            ("28", "BUY", 2, 101, "b"),
            ("28", "SELL", 2, 110, "s"),
            ("29", "BUY", 10, 1, "future"),
        ]:
            j.put(
                "insert into fills values(?,?,?,?,?,?,?,?,?,?)",
                "2026-12-" + t + " 10:00:00",
                "ABC",
                side,
                n,
                price,
                "0.30",
                str(price),
                ref,
                "v",
                1,
            )
        j.put(
            "insert into daily values('2026-12-28','ABC',3,2,0,0,4,'5.25',400,'CLOSE CHECKED',NULL)"
        )
        msg = " ".join(section(j.db, "2026-12-28", "PAPER"))
        self.assertIn("ABC / 매수 1건 / 3주 / $302.00", msg)
        self.assertIn("실현손익 $+39.50", msg)
        self.assertIn("ABC 4주", msg)
        self.assertIn("평가손익 $+5.25", msg)
        j.put("update daily set status='PENDING'")
        self.assertIn("평가손익 종가 미확인", section(j.db, "2026-12-28", "PAPER"))

    def test_symbols(self):
        j = Journal(":memory:", "mock")
        self.addCleanup(j.db.close)
        for symbol, side, qty, price, ref in [
            ("ABC", "BUY", 1, 100, "a"), ("ABC", "BUY", 2, 101, "a"),
            ("XYZ", "BUY", 5, 200, "b"), ("ABC", "SELL", 1, 105, "c"),
            ("XYZ", "SELL", 2, 210, "d"),
        ]:
            j.put("insert into fills values(?,?,?,?,?,?,?,?,?,?)",
                  "2026-12-28 10:00:00", symbol, side, qty, price, "0.30",
                  str(price), ref, "v", 1)
        lines = section(j.db, "2026-12-28", "PAPER")
        self.assertEqual(lines[1:5], [
            "ABC / 매수 1건 / 3주 / $302.00", "XYZ / 매수 1건 / 5주 / $1,000.00",
            "ABC / 매도 1건 / 1주 / $105.00", "XYZ / 매도 1건 / 2주 / $420.00"])

    @patch.dict(os.environ, {}, clear=True)
    def test_portfolio_links(self):
        sid = "x" * 30
        self.assertTrue(url(sid, "PAPER").endswith("/edit#gid=101"))
        os.environ["PAPER_PORTFOLIO_GID"] = "1234"
        os.environ["LIVE_PORTFOLIO_GID"] = "5678"
        self.assertTrue(url(sid, "PAPER").endswith("/edit#gid=1234"))
        self.assertTrue(url(sid, "LIVE").endswith("/edit#gid=5678"))
        with self.assertRaises(ValueError):
            url(sid + "#gid=1", "PAPER")
        os.environ["LIVE_PORTFOLIO_GID"] = "1&range=A1"
        with self.assertRaises(ValueError):
            url(sid, "LIVE")

    def test_carry(self):
        j = Journal(":memory:", "mock")
        self.addCleanup(j.db.close)
        j.put(
            "insert into orders values('2026-12-24','ABC','SELL',3,'Working','s',4,'v',1,1)"
        )
        j.put("insert into limits_log values('s','100','GTD')")
        j.put("insert into order_expiry values('s','20261228-21:00:00')")
        msg = " ".join(section(j.db, "2026-12-24", "PAPER"))
        self.assertIn("매도 대기 ABC 3주 / 지정가 $100 / 12-28 16:00 ET까지", msg)
        self.assertNotIn("확인 필요 주문", msg)
        self.assertIn("확인 필요 주문 1건", section(j.db, "2026-12-28", "PAPER"))

    def test_calendar(self):
        self.assertIsNone(due(date(2026, 12, 25)))
        self.assertIsNone(due(date(2026, 12, 26)))
        self.assertEqual(due(date(2027, 11, 26)).strftime("%H:%M"), "13:25")
        self.assertEqual(due(date(2026, 12, 28)).strftime("%H:%M"), "16:25")

    @patch("close_report.summary", return_value="test")
    def test_retry(self, _):
        state = sqlite3.connect(":memory:")
        self.addCleanup(state.close)
        cfg = {"start": "2026-12-25", "sheets": {}}
        send = Mock(side_effect=[False, True])

        def run(hour, minute):
            tick(datetime(2026, 12, 28, hour, minute, tzinfo=ET), cfg, state, send)

        run(16, 24)
        send.assert_not_called()
        with self.assertRaises(RuntimeError):
            run(16, 25)
        run(16, 30)
        run(17, 0)
        self.assertEqual(send.call_count, 2)
