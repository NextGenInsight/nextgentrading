"""Reproduce the two sources delivered by ib_async without placing orders."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from broker import Broker
from journal import ET, Journal


class ExecutionTime(TestCase):
    def setUp(self):
        self.b = object.__new__(Broker)
        self.b.ib = ib = MagicMock()
        self.b.env = "PAPER"
        self.b.account = "DU1"
        self.b.pnl = NS(dailyPnL=0)
        self.j = Journal(":memory:", ["PAPER", "mock"])
        self.addCleanup(self.j.db.close)
        self.enterContext(patch("safety.alert"))
        ib.isConnected.return_value = True
        ib.reqAllOpenOrders.return_value = []
        ib.reqCurrentTime.side_effect = lambda: datetime.now(UTC)
        self.contract = NS(symbol="NVDA", conId=1, secType="STK", currency="USD")

    def prepare(self, env, submitted, stamp, delta=1):
        self.b.env = env
        account = self.b.account = "DU1" if env == "PAPER" else "U1"
        ib = self.b.ib
        ib.managedAccounts.return_value = [account]
        ib.accountValues.return_value = [
            NS(account=account, tag=t, value="10000", currency="USD")
            for t in ("NetLiquidation", "TotalCashValue", "AvailableFunds")
        ]
        self.j.put(
            "insert into orders values(?, 'NVDA','BUY',5,'Unconfirmed','r',11,'v',1,1)",
            submitted,
        )
        ib.reqPositions.return_value = [
            NS(account=account, position=5, contract=self.contract)
        ]

        def fill(time, cached):
            return NS(
                contract=self.contract,
                execution=NS(
                    time=time,
                    execId="ex",
                    acctNumber=account,
                    orderRef="r",
                    permId=11,
                    side="BOT",
                    shares=5,
                    price=140.29,
                ),
                commissionReport=NS(
                    execId="ex" if cached else "",
                    currency="USD",
                    commission=1.000015 if cached else 0,
                ),
            )

        self.query = fill(stamp, False)
        self.cached = fill(stamp - timedelta(hours=delta), True)
        ib.reqExecutions.return_value = [self.query]
        ib.fills.return_value = [self.cached]

    def verify(self, expected):
        self.b.reconcile(self.j)
        self.b.reconcile(self.j)
        self.assertFalse(self.j.quarantine)
        self.assertEqual(
            self.j.all("select ts,fee from fills"), [(expected, "1.000015")]
        )
        messages = self.j.all("select message from fill_outbox")
        self.assertEqual(len(messages), 1)
        self.assertIn(expected + " ET", messages[0][0])

    def test_paper_first_buy(self):
        self.prepare(
            "PAPER",
            "2026-12-29 10:15:12",
            datetime(2026, 12, 29, 15, 15, 12, tzinfo=UTC),
        )
        self.verify("2026-12-29 10:15:12")

    def test_paper_delayed_fill_and_reconnect(self):
        self.prepare(
            "PAPER",
            "2026-12-29 12:20:11",
            datetime(2026, 12, 29, 12, 23, 59, tzinfo=ET),
        )
        self.b.reconcile(self.j)
        del self.b._confirmed
        self.cached.execution.time = self.query.execution.time
        self.verify("2026-12-29 12:23:59")

    def test_live_summer(self):
        self.prepare(
            "LIVE",
            "2026-07-01 10:00:00",
            datetime(2026, 7, 1, 16, 5, tzinfo=ZoneInfo("Europe/Amsterdam")),
            2,
        )
        self.verify("2026-07-01 10:05:00")

    def test_live_different_dst_weeks(self):
        self.prepare(
            "LIVE",
            "2026-03-16 10:00:00",
            datetime(2026, 3, 16, 15, 5, tzinfo=ZoneInfo("Europe/Amsterdam")),
            0,
        )
        self.verify("2026-03-16 10:05:00")

    def test_inflight(self):
        self.prepare(
            "PAPER", "2026-12-29 10:00:00", datetime(2026, 12, 29, 10, 5, tzinfo=ET)
        )
        self.b.ib.reqExecutions.side_effect = [[], [self.query], []]
        self.verify("2026-12-29 10:05:00")

    def test_no_history(self):
        self.prepare(
            "PAPER", "2026-12-29 10:00:00", datetime(2026, 12, 29, 10, 5, tzinfo=ET)
        )
        self.b.ib.reqExecutions.return_value = []
        with self.assertRaisesRegex(ValueError, "PENDING execution history"):
            self.b.reconcile(self.j)
        self.assertFalse(self.j.all("select * from fills"))

    def test_price_conflict(self):
        self.prepare(
            "PAPER", "2026-12-29 10:00:00", datetime(2026, 12, 29, 10, 5, tzinfo=ET)
        )
        self.cached.execution.price += 1
        self.b.reconcile(self.j)
        self.assertIn("NVDA", self.j.quarantine)
        self.assertFalse(self.j.all("select * from fills"))

    def test_impossible_time(self):
        self.prepare(
            "LIVE", "2026-12-29 10:00:00", datetime(2026, 12, 29, 9, 5, tzinfo=ET)
        )
        self.b.reconcile(self.j)
        self.assertIn("NVDA", self.j.quarantine)
        self.assertFalse(self.j.all("select * from fills"))
