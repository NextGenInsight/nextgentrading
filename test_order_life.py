from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock
from journal import Journal
import order_life as life
import safety


class Durations(TestCase):
    def setUp(self):
        self.j = Journal(":memory:", "mock")
        self.addCleanup(self.j.db.close)
        self.ib = Mock()
        self.ib.reqCompletedOrders.return_value = []
        self.j.put(
            "insert into orders values('2026-12-24','ABC','BUY',3,'Unconfirmed','r',3,'v',1,1)"
        )
        self.j.put("insert into limits_log values('r','100','DAY')")
        self.j.put("insert into order_expiry values('r','')")
        self.t = NS(
            contract=NS(symbol="ABC", conId=1),
            order=NS(
                orderRef="r",
                account="DU1",
                action="BUY",
                orderType="LMT",
                lmtPrice=100.0,
                outsideRth=False,
                totalQuantity=3,
                permId=3,
                tif="DAY",
            ),
            orderStatus=NS(status="Submitted"),
        )

    def reconcile(self):
        safety.resolve(self.j, self.ib, "DU1", [self.t], "PAPER")

    def test_holiday_weekend(self):
        self.assertEqual(
            life.next_close(
                "20261225:CLOSED;20261228:0930-20261228:1600", date(2026, 12, 24)
            ),
            "20261228-21:00:00",
        )
        self.assertEqual(
            life.next_close(
                "20270118:CLOSED;20270119:0930-20270119:1600", date(2027, 1, 15)
            ),
            "20270119-21:00:00",
        )

    def test_early(self):
        self.assertEqual(
            life.next_close(
                "20271125:CLOSED;20271126:0930-20271126:1300", date(2027, 11, 24)
            ),
            "20271126-18:00:00",
        )

    def test_missing(self):
        with self.assertRaises(ValueError):
            life.next_close("20261229:0930-20261229:1600", date(2026, 12, 24))

    def test_dst(self):
        self.assertEqual(
            life.next_close("20270315:0930-20270315:1600", date(2027, 3, 12)),
            "20270315-20:00:00",
        )

    def test_working_then_partial_then_cancel(self):
        cfg = dict(fee=D("1"), buffer=D("5"))
        self.reconcile()
        self.assertEqual(life.reserved(self.j, cfg), D("316.05"))
        self.j.record(
            "r", "x", "ABC", "BUY", 1, D(99), D("0.2"), "2026-12-24 10:00:00", 1
        )
        self.reconcile()
        self.assertEqual(life.reserved(self.j, cfg), D("211.05"))
        self.t.orderStatus.status = "Cancelled"
        self.t.order.filledQuantity = 1
        self.ib.reqCompletedOrders.return_value = [self.t]
        safety.resolve(self.j, self.ib, "DU1", [], "PAPER")
        self.assertEqual(life.reserved(self.j, cfg), 0)
        self.assertEqual(self.j.book("ABC")["qty"], 1)

    def test_overnight(self):
        self.j.record(
            "r", "x", "ABC", "BUY", 3, D(99), D("0.2"), "2026-12-24 10:00:00", 1
        )
        self.j.put(
            "insert into orders values('2026-12-24','ABC','SELL',3,'Unconfirmed','s',4,'v',1,1)"
        )
        self.j.put("insert into limits_log values('s','100','GTD')")
        self.j.put("insert into order_expiry values('s','20261228-21:00:00')")
        o = self.t.order
        o.orderRef = "s"
        o.action = "SELL"
        o.tif = "GTD"
        o.permId = 4
        o.goodTillDate = "20261228 16:00:00 US/Eastern"
        self.reconcile()
        self.j.record(
            "s", "y", "ABC", "SELL", 1, D(101), D("0.1"), "2026-12-28 09:30:01", 1
        )
        self.reconcile()
        self.assertEqual(
            self.j.all("select state from orders where ref='s'"), [("Partial",)]
        )
        self.assertEqual(life.reserved(self.j, dict()), 0)
        o.goodTillDate = "20261229-21:00:00"
        with self.assertRaises(ValueError):
            self.reconcile()

    def test_changed(self):
        self.t.order.lmtPrice = 101
        with self.assertRaises(ValueError):
            self.reconcile()
