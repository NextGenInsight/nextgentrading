import unittest, tempfile, json
from unittest.mock import Mock, patch, MagicMock
from types import SimpleNamespace as NS
from decimal import Decimal as D
from datetime import timedelta
from pathlib import Path
from journal import Journal, now, day
from broker import Broker
from engine import validate
from layout import rows
from main import cycle, submit
from manage import recover
import safety


class Guards(unittest.TestCase):
    def setUp(self):
        self.j = Journal(":memory:", "mock")
        self.addCleanup(self.j.db.close)
        self.ib = Mock()
        self.ib.reqCompletedOrders.return_value = []
        self.order = NS(
            orderRef="r", account="DU1", permId=3, action="BUY", filledQuantity=0
        )
        self.trade = NS(
            contract=NS(conId=1),
            order=self.order,
            orderStatus=NS(status="Cancelled", filled=0),
            log=[],
        )
        self.j.put(
            "insert into orders values('2020-01-01','ABC','BUY',3,'Unconfirmed','r',3,'v',1,1)"
        )
        m = rows("PAPER")
        m["Master"].extend([["Y", s, 1, 1, 1, 10, "Rebound"] for s in ("ABC", "XYZ")])
        for i, v in [(3, "Y"), (4, "N"), (15, 100), (16, 2), (17, 5000)]:
            m["Rules"][i - 1][1] = v
        self.cfg = validate("PAPER", m["Master"], m["Rules"])

    def resolve(self):
        safety.resolve(self.j, self.ib, "DU1", [], "PAPER")

    def state(self):
        return self.j.all("select state from orders where ref='r'")[0][0]

    def test_cancel_after_restart(self):
        self.ib.reqCompletedOrders.return_value = [self.trade]
        self.resolve()
        self.assertEqual(self.state(), "Cancelled")

    def test_partial_expiry(self):
        self.j.record("r", "e", "ABC", "BUY", 1, D(11), D(1), day() + " 10:00:00", 1)
        self.trade.orderStatus.status = "Expired"
        self.ib.reqCompletedOrders.return_value = [self.trade]
        with patch("safety.alert"):
            self.resolve()
        self.assertEqual(self.j.quarantine, {"ABC"})
        self.j.quarantine.clear()
        self.order.filledQuantity = 1
        self.resolve()
        self.assertEqual(self.state(), "Expired")
        self.assertEqual(self.j.book("ABC")["qty"], 1)

    @patch("safety.alert")
    def test_reject(self, alert):
        self.trade.orderStatus.status = "Inactive"
        self.trade.log = [NS(errorCode=201)]
        safety.evidence(self.j, self.trade)
        self.resolve()
        self.assertEqual(self.state(), "Rejected")
        alert.assert_called_once()

    def test_unknown_doesnt_clear(self):
        for status in ("PendingCancel", "Submitted", "PreSubmitted", "PendingSubmit"):
            self.trade.orderStatus.status = status
            self.ib.reqCompletedOrders.return_value = [self.trade]
            with self.assertRaises(ValueError):
                self.resolve()
        self.ib.reqCompletedOrders.return_value = []
        self.trade.orderStatus.status = "Cancelled"
        self.trade.log = [NS(errorCode=999)]
        safety.evidence(self.j, self.trade)
        with self.assertRaises(ValueError):
            self.resolve()
        with self.assertRaises(ValueError):
            safety.resolve(self.j, self.ib, "DU1", [self.trade], "PAPER")

    def test_manual_guard(self):
        with self.assertRaises(ValueError):
            recover(self.j.db, "r", 1, "CONFIRM-CLOSED-r")
        recover(self.j.db, "r", 0, "CONFIRM-CLOSED-r")
        self.assertEqual(self.state(), "VerifiedClosed")

    def test_spread(self):
        for q in [(100, 101), (100, 99), (0, 0)]:
            with self.assertRaises(ValueError):
                safety.prices((100, 100), q, "BUY")

    def test_order(self):
        b = object.__new__(Broker)
        b.ib = MagicMock()
        b.ib.managedAccounts.return_value = ["DU1"]
        b.account = "DU1"
        b.armed = True
        b.cache = {
            "ABC": [
                NS(conId=1),
                None,
                None,
                [now() - timedelta(hours=1), now() + timedelta(hours=1)],
            ]
        }
        import order_life

        next_day = now().date() + timedelta(days=1)
        while next_day.weekday() >= 5:
            next_day += timedelta(days=1)
        key = next_day.strftime("%Y%m%d")
        b.hours = {"ABC": f"{key}:0930-{key}:1600"}
        b.snap = {"ABC": [now() - timedelta(seconds=920)]}
        for side, price in [("BUY", "100.03"), ("SELL", "100.01")]:
            p = safety.prices(
                (D("100.01"), D("100.03")), (D("99.98"), D("100.02")), side
            )
            expiry = (
                ""
                if side == "BUY"
                else order_life.next_close(b.hours["ABC"], now().date())
            )
            b.send("ABC", 1, side, "abc", p, self.j, expiry)
            order = b.ib.placeOrder.call_args.args[1]
            self.assertEqual(
                (
                    order.orderType,
                    order.tif,
                    order.action,
                    order.lmtPrice,
                    order.outsideRth,
                ),
                ("LMT", "DAY" if side == "BUY" else "GTD", side, float(price), False),
            )

            self.assertEqual(order.goodTillDate, expiry)

    def test_gap(self):
        self.j.put("insert into equity values('2020-01-01',1000,1200)")
        self.assertEqual(safety.baseline(self.j, D(900)), 300)
        self.assertEqual(safety.baseline(self.j, D(920), D(-400)), 400)

    def test_eur(self):
        data = [
            NS(account="DU1", tag=t, currency=c, value=v)
            for t, c, v in [
                ("NetLiquidation", "EUR", "900"),
                ("AvailableFunds", "EUR", "90"),
                ("TotalCashValue", "EUR", "180"),
                ("CashBalance", "USD", "80"),
                ("ExchangeRate", "USD", "0.9"),
            ]
        ]
        self.assertEqual(safety.balances(data, "DU1")[:2], (1000, 80))
        for x in data:
            if x.currency == "USD":
                x.tag = "$LEDGER-" + x.tag
        self.assertEqual(safety.balances(data, "DU1")[:2], (1000, 80))
        with self.assertRaises(ValueError):
            safety.balances(data[:-1], "DU1")
        data[3].value = "-1"
        self.assertLessEqual(safety.balances(data, "DU1")[1], 0)
        self.assertEqual(safety.balances(data, "DU1", simulated=True)[1], 100)

    def test_linux_machine(self):
        with (
            patch("safety.sys.platform", "linux"),
            patch.object(Path, "read_text", return_value="a" * 32),
        ):
            self.assertEqual(len(safety.machine.__wrapped__()), 16)
        with (
            patch("safety.sys.platform", "linux"),
            patch.object(Path, "read_text", return_value=""),
        ):
            with self.assertRaises(ValueError):
                safety.machine.__wrapped__()

    def test_master_profit_targets(self):
        with tempfile.TemporaryDirectory() as tmp, patch("safety.HOME", Path(tmp)), patch("safety.machine", return_value="one"):
            c, stocks, ver = self.cfg
            for env in ("PAPER","LIVE"):
                approved = safety.policy(self.cfg, env)
                path = Path(tmp) / (env + ".limits.json")
                path.write_text(json.dumps(approved))
                for side in ("BUY", "SELL"):
                    lower = c, dict(stocks, ABC=("Y",1,1,D("0.50"),10)), ver
                    safety.authorize(lower, env, side, "ABC")
                    excess = c, dict(stocks, ABC=("Y",1,2,D("0.50"),10)), ver
                    with self.assertRaisesRegex(ValueError,"symbol approval"):
                        safety.authorize(excess,env,side,"ABC")
            approved.pop("target_source")
            path.write_text(json.dumps(approved))
            with self.assertRaisesRegex(ValueError,"symbol approval"):
                safety.authorize(lower,"LIVE","SELL","ABC")

    def test_host_limits(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch("safety.HOME", Path(d)),
            patch("safety.machine", return_value="one"),
        ):
            (Path(d) / "PAPER.limits.json").write_text(
                json.dumps(safety.policy(self.cfg, "PAPER"))
            )
            safety.authorize(self.cfg, "PAPER", "BUY")
            self.cfg[0]["orders"] += 1
            with self.assertRaises(ValueError):
                safety.authorize(self.cfg, "PAPER", "BUY")
            with patch("safety.machine", return_value="two"):
                with self.assertRaises(ValueError):
                    safety.authorize(self.cfg, "PAPER", "SELL")

    @patch("safety.alert")
    def test_symbol_isolation(self, alert):
        api = Mock(armed=False, pending=0)
        api.reconcile.return_value = (10000, 10000)
        api.subscribe.side_effect = [ValueError("DATA stale"), None]
        api.cache = {"XYZ": [None, None, None, []]}
        api.closing_price.return_value = None
        sh = Mock(env="PAPER")
        cycle(self.j, api, sh, self.cfg)
        api.closing_price.assert_called_once_with("XYZ")
        alert.assert_called_once()
        self.assertEqual(sh.write.call_args.args[0]["Dashboard!B3:B14"][6], [0])

    def test_sheet_outage(self):
        api = Mock(armed=True)
        api.reconcile.return_value = (10000, 10000)
        sh = Mock()
        sh.read.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            submit(
                self.j, api, sh, self.cfg, "XYZ", 1, "BUY", "other", 1, (10, 10), now()
            )
        api.send.assert_not_called()

    @patch("safety.alert")
    def test_alert_redaction(self, alert):
        safety.fault("LIVE", RuntimeError("secret"))
        self.assertNotIn("secret", str(alert.call_args))
