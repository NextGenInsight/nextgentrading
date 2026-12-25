from unittest import TestCase
from unittest.mock import Mock, patch
from decimal import Decimal as D
from journal import Journal
import safety


class Cancellation(TestCase):
    def setUp(self):
        self.j = Journal(":memory:", ["PAPER", "mock"])
        self.addCleanup(self.j.db.close)
        self.ib = Mock()
        self.ib.reqCompletedOrders.return_value = []
        self.j.put(
            "insert into orders values('2026-12-24','ABC','BUY',5,'Working','r',3,'v',1,1)"
        )
        self.j.put("insert into limits_log values('r','100.25','DAY')")

    def resolve(self):
        safety.resolve(self.j, self.ib, "DU1", [], "PAPER")

    def messages(self):
        return self.j.all("select message from fill_outbox where eid='cancel:r'")

    def test_expired_day(self):
        self.j.put("insert into evidence values('r','Expired',0)")
        self.resolve()
        self.resolve()
        self.assertEqual(len(self.messages()), 1)
        msg = self.messages()[0][0]
        self.assertIn("[PAPER] ABC 매수 만료 자동취소 (DAY)", msg)
        self.assertIn("취소 5주 / 주당 지정가 USD 100.25", msg)

    def test_partial_sell(self):
        self.j.notify_env = "LIVE"
        self.j.put("update orders set side='SELL'")
        self.j.put("update limits_log set tif='GTD'")
        self.j.record(
            "r",
            "fill",
            "ABC",
            "SELL",
            2,
            D("101.55"),
            D("0.12"),
            "2026-12-24 10:00:00",
            1,
        )
        self.j.put("insert into evidence values('r','Cancelled',2)")
        self.resolve()
        msg = self.messages()[0][0]
        self.assertIn("[LIVE] ABC 매도 미체결 잔량 취소 (GTD)", msg)
        self.assertIn("취소 3주 / 주당 지정가 USD 100.25 / 주문 5주 중 체결 2주", msg)
        self.assertNotIn("자동취소", msg)

    def test_pending(self):
        with self.assertRaises(ValueError):
            self.resolve()
        self.assertFalse(self.messages())

    def test_full(self):
        self.j.record(
            "r", "fill", "ABC", "BUY", 5, D(99), D("0.12"), "2026-12-24 10:00:00", 1
        )
        self.resolve()
        self.assertFalse(self.messages())

    @patch("safety.alert")
    def test_reject(self, alert):
        self.j.put("insert into evidence values('r','Rejected',0)")
        self.resolve()
        self.assertFalse(self.messages())
        alert.assert_called_once()
