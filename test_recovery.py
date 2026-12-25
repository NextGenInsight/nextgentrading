"""Offline recovery, quarantine, quote guards and startup checks."""

import os
import tempfile
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

import live_control
import main
import manage
import safety
from broker import Broker
from engine import validate
from journal import ET, Journal
from layout import rows

NOW = datetime(2026, 12, 28, 11, 0, 10, tzinfo=ET)
TODAY = "2026-12-28"


class Recovery(TestCase):
    def setUp(self):
        for target, value in [
            ("safety.now", NOW),
            ("broker.now", NOW),
            ("main.now", NOW),
            ("journal.now", NOW),
        ]:
            self.enterContext(patch(target, return_value=value))
        self.alert = self.enterContext(patch("safety.alert"))
        self.enterContext(
            patch.dict(
                os.environ,
                dict(PAPER_ACCOUNT="DU1", PAPER_SHEET="sheet", IB_PORT="7497"),
            )
        )
        self.j = Journal(":memory:", ["PAPER", "sheet", "DU1"])
        self.addCleanup(self.j.db.close)
        self.ib = MagicMock()
        self.ib.managedAccounts.return_value = ["DU1"]
        self.ib.isConnected.return_value = True
        self.ib.reqCurrentTime.return_value = NOW
        self.enterContext(patch("time.time", return_value=NOW.timestamp()))
        self.ib.reqAllOpenOrders.return_value = []
        self.ib.reqCompletedOrders.return_value = []
        self.ib.reqExecutions.return_value = []
        self.ib.fills.return_value = []
        self.ib.reqPositions.return_value = []
        self.ib.accountValues.return_value = [
            NS(account="DU1", tag=t, value="10000", currency="USD")
            for t in ("NetLiquidation", "TotalCashValue", "AvailableFunds")
        ]
        self.b = object.__new__(Broker)
        self.b.ib = self.ib
        self.b.env = "PAPER"
        self.b.account = "DU1"
        self.b.pnl = NS(dailyPnL=0)
        self.b.armed = True
        self.j.put(
            "insert into orders values(?,?,?,?,?,?,?,?,?,?)",
            str(NOW - timedelta(minutes=5))[:19],
            "ABC",
            "BUY",
            4,
            "Unconfirmed",
            "a",
            10,
            "v",
            1,
            1,
        )
        self.j.put("insert into limits_log values('a','100','DAY')")
        self.o = NS(
            orderRef="a",
            permId=10,
            account="DU1",
            action="BUY",
            lmtPrice=100,
            orderType="LMT",
            outsideRth=False,
            totalQuantity=4,
            tif="DAY",
            filledQuantity=0,
        )
        self.t = NS(
            order=self.o,
            contract=NS(conId=1, symbol="ABC"),
            orderStatus=NS(status="Inactive", filled=0),
            log=[],
        )
        m = rows("PAPER")
        m["Master"].extend(
            [["Y", s, 1, 1, 1, 10, "Rebound"] for s in ("ABC", "BBB", "CCC")]
        )
        for i, v in [(3, "Y"), (4, "N"), (15, 100), (16, 2), (17, 5000)]:
            m["Rules"][i - 1][1] = v
        self.cfg = validate("PAPER", m["Master"], m["Rules"])

    def resolve(self):
        safety.resolve(self.j, self.ib, "DU1", self.ib.reqAllOpenOrders(), "PAPER")

    def state(self):
        return self.j.all("select state from orders where ref='a'")[0][0]

    def test_absence_after_five_minutes(self):
        self.resolve()
        self.assertEqual(self.state(), "Cancelled")
        self.ib.reqCompletedOrders.assert_called_once_with(apiOnly=True)
        self.ib.reqExecutions.assert_called_once()

    def test_absence_not_enough(self):
        for perm, age in [(None, 301), (0, 600), (10, 299)]:
            self.j.put(
                "update orders set perm=?,ts=?",
                perm,
                str(NOW - timedelta(seconds=age))[:19],
            )
            with self.assertRaisesRegex(ValueError, "PENDING"):
                self.resolve()
            self.assertEqual(self.state(), "Unconfirmed")

    def test_execution_prevents_inference(self):
        self.ib.reqExecutions.return_value = [NS(execution=NS(orderRef="a"))]
        with self.assertRaisesRegex(ValueError, "PENDING"):
            self.resolve()
        self.assertEqual(self.state(), "Unconfirmed")

    def test_inactive_without_201(self):
        self.ib.reqCompletedOrders.return_value = [self.t]
        self.resolve()
        self.assertEqual(self.state(), "Rejected")

    def test_inactive_age_and_open(self):
        self.ib.reqCompletedOrders.return_value = [self.t]
        self.ib.reqAllOpenOrders.return_value = [self.t]
        with self.assertRaises(ValueError):
            self.resolve()
        self.assertEqual(self.state(), "Unconfirmed")
        self.ib.reqAllOpenOrders.return_value = []
        self.j.put("update orders set ts=?", str(NOW - timedelta(seconds=299))[:19])
        with self.assertRaisesRegex(ValueError, "PENDING"):
            self.resolve()

    def test_no_inference_for_pending(self):
        for status in ("PreSubmitted", "PendingSubmit"):
            self.t.orderStatus.status = status
            safety.evidence(self.j, self.t)
            with self.assertRaisesRegex(ValueError, "PENDING"):
                self.resolve()
            self.assertEqual(self.state(), "Unconfirmed")

    def close_today(self):
        with patch("manage.IB", return_value=self.ib):
            manage.recover(self.j.db, "a", 0, "CONFIRM-CLOSED-a", env="PAPER")

    def test_readonly_close(self):
        self.close_today()
        self.assertTrue(self.ib.connect.call_args.kwargs["readonly"])
        self.ib.placeOrder.assert_not_called()
        self.ib.disconnect.assert_called_once()
        self.assertEqual(self.state(), "VerifiedClosed")
        self.assertIn(
            "permId=10",
            self.j.all("select info from events where event='MANUAL CLOSED'")[0][0],
        )

    def test_close_rejects_bad_evidence(self):
        for name, value in [
            ("reqAllOpenOrders", [self.t]),
            ("reqCompletedOrders", [self.t]),
            ("reqExecutions", [NS(execution=self.o)]),
            ("fills", [NS(execution=self.o)]),
            ("managedAccounts", ["DU2"]),
            ("isConnected", False),
        ]:
            method = getattr(self.ib, name)
            previous = method.return_value
            method.return_value = value
            with self.assertRaises(ValueError):
                self.close_today()
            method.return_value = previous
        with self.assertRaises(ValueError):
            manage.recover(self.j.db, "a", 0, "no", env="PAPER")
        self.j.put("update orders set perm=null")
        with self.assertRaises(ValueError):
            self.close_today()
        self.assertEqual(self.state(), "Unconfirmed")
        self.ib.placeOrder.assert_not_called()
        self.assertFalse(self.j.all("select * from events"))

    def test_disconnected_snapshot_cannot_close(self):
        self.ib.isConnected.return_value = False
        with self.assertRaisesRegex(ValueError, "ACCOUNT"):
            self.resolve()
        self.assertEqual(self.state(), "Unconfirmed")

    def test_matching_executions_keep_partial_without_open_row(self):
        self.j.record("a", "f", "ABC", "BUY", 1, D(100), D(0), TODAY + " 09:40:00", 1)
        self.ib.reqExecutions.return_value = [NS(execution=NS(orderRef="a", shares=1))]
        self.resolve()
        self.assertEqual(self.state(), "Partial")
        self.assertFalse(self.j.quarantine)
        self.ib.reqExecutions.return_value = []
        self.resolve()
        self.assertEqual(self.j.quarantine, {"ABC"})

    def test_late_quarantine_blocks_buy_and_affected_sell(self):
        api = Mock(armed=True)

        def late(j):
            j.quarantine.add("ABC")
            return 10000, 10000

        api.reconcile.side_effect = late
        for symbol, side in [("ABC", "BUY"), ("ABC", "SELL"), ("BBB", "BUY")]:
            self.j.quarantine.clear()
            self.assertFalse(
                main.submit(
                    self.j,
                    api,
                    Mock(),
                    self.cfg,
                    symbol,
                    1,
                    side,
                    "new",
                    1,
                    (100, 100),
                    NOW,
                )
            )
        api.send.assert_not_called()
        self.assertFalse(self.j.all("select ref from orders where ref='new'"))

    def test_close_query_failure_rolls_back(self):
        self.ib.reqCompletedOrders.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.close_today()
        self.assertEqual(self.state(), "Unconfirmed")
        self.ib.disconnect.assert_called_once()
        self.ib.placeOrder.assert_not_called()

    def test_no_inference_if_snapshot_began_before_threshold(self):
        with self.assertRaisesRegex(ValueError, "PENDING"):
            safety.resolve(
                self.j, self.ib, "DU1", [], "PAPER", [], NOW - timedelta(seconds=1)
            )
        self.assertEqual(self.state(), "Unconfirmed")

    def test_partial_match_and_mismatch(self):
        self.j.record("a", "f", "ABC", "BUY", 1, D(100), D(0), TODAY + " 09:40:00", 1)
        self.t.orderStatus.status = "Submitted"
        self.t.orderStatus.filled = 1
        self.ib.reqAllOpenOrders.return_value = [self.t]
        self.resolve()
        self.assertEqual(self.state(), "Partial")
        self.assertFalse(self.j.quarantine)
        self.t.orderStatus.filled = 2
        self.resolve()
        self.assertEqual(self.j.quarantine, {"ABC"})
        self.alert.assert_called_once()

    def test_quarantine_allows_other_sell(self):
        self.j.record("a", "f", "ABC", "BUY", 1, D(100), D(0), TODAY + " 09:40:00", 1)
        self.t.orderStatus.status = "Submitted"
        self.t.orderStatus.filled = 2
        self.ib.reqAllOpenOrders.return_value = [self.t]
        for sym, cid in [("BBB", 2), ("CCC", 3)]:
            self.j.put(
                "insert into orders values(?,?,?,?,?,?,?,?,?,?)",
                TODAY,
                sym,
                "BUY",
                1,
                "Unconfirmed",
                sym,
                20 + cid,
                "v",
                1,
                cid,
            )
            self.j.record(
                sym, sym, sym, "BUY", 1, D(80), D(0), TODAY + " 09:50:00", cid
            )
        b = self.b
        b.subscribe = Mock()
        b.authorize = Mock(return_value=safety.quote_limits({}))
        b.send = Mock(return_value=100)
        b.hours = {"CCC": "20261229:0930-20261229:1600"}
        b.cache = {}
        for sym, cid in [("ABC", 1), ("BBB", 2), ("CCC", 3)]:
            con = NS(symbol=sym, conId=cid, secType="STK", currency="USD")
            self.ib.reqPositions.return_value.append(
                NS(account="DU1", contract=con, position=1)
            )
            b.cache[sym] = (
                con,
                None,
                None,
                [NOW - timedelta(hours=1), NOW + timedelta(hours=1)],
            )
        b.bars = Mock(return_value=([(100, 90, 95)] * 4, NOW - timedelta(seconds=10)))
        b.quotes = Mock(return_value=(D(100), D("100.01")))
        sh = Mock(env="PAPER")
        sh.read.return_value = self.cfg
        with patch(
            "main.decide",
            side_effect=[("BUY", "Rebound", 0), ("SELL", "Net target", 10)],
        ):
            main.cycle(self.j, b, sh, self.cfg)
        self.assertEqual(
            [x.args[0] for x in b.subscribe.call_args_list], ["BBB", "CCC"]
        )
        self.assertEqual(
            self.j.all("select s,side from decisions order by rowid"),
            [("BBB", "WAIT"), ("CCC", "SELL")],
        )
        b.send.assert_called_once()
        self.assertEqual(b.send.call_args.args[:3], ("CCC", 1, "SELL"))
        self.assertEqual(self.j.quarantine, {"ABC"})

    def test_unknown_fill_and_position(self):
        self.j.put("update orders set state='Cancelled'")
        self.ib.reqExecutions.return_value = [
            NS(
                contract=self.t.contract,
                execution=NS(
                    execId="unknown", time=NOW, acctNumber="DU1", orderRef="manual"
                ),
            )
        ]
        self.ib.reqPositions.return_value = [
            NS(
                account="DU1",
                position=4,
                contract=NS(symbol="BBB", conId=2, currency="USD", secType="STK"),
            )
        ]
        self.b.reconcile(self.j)
        self.assertEqual(self.j.quarantine, {"ABC", "BBB"})
        self.assertEqual(self.alert.call_count, 2)

    def test_account_failures_global(self):
        self.ib.accountValues.return_value = []
        with self.assertRaisesRegex(ValueError, "ACCOUNT"):
            self.b.reconcile(self.j)
        self.ib.managedAccounts.return_value = ["DU2"]
        with self.assertRaisesRegex(ValueError, "ACCOUNT"):
            self.b.reconcile(self.j)

    def test_error_filter(self):
        event = self.ib.errorEvent
        self.b.watch_errors(self.j)
        handler = event.__iadd__.call_args.args[0]
        for code in (2104, 2106, 354, 201, 201):
            handler(12, code, "x" * 200)
        self.assertEqual(
            self.j.all("select event,info from events"), [("IB ERROR 201", "x" * 160)]
        )
        self.alert.assert_called_once_with("PAPER", "201")

    def test_raw_fx_and_gtd(self):
        for v in self.ib.accountValues.return_value:
            v.currency = "EUR"
        self.ib.accountValues.return_value.append(
            NS(
                account="DU1",
                tag="$LEDGER-ExchangeRate",
                value="0.934500",
                currency="USD",
            )
        )
        original = self.ib.wrapper.openOrder
        self.b.reconcile(self.j)
        self.o.tif = "GTD"
        self.o.goodTillDate = "20261229 16:00:00 US/Eastern"
        self.ib.wrapper.openOrder(1, self.t.contract, self.o, self.t.orderStatus)
        original.assert_called_once()
        raw = self.j.all("select info from events where event='GTD OPEN'")[0][0]
        self.assertIn(self.o.goodTillDate, raw)
        self.assertIn('"tif": "GTD"', raw)
        safety.log_gtd(self.j, [self.t])
        self.assertIn(
            "0.934500", self.j.all("select info from events where event='FX'")[0][0]
        )
        self.assertIn(
            self.o.goodTillDate,
            self.j.all("select info from events where event='GTD'")[0][0],
        )

    def test_drops(self):
        api = Mock(armed=True, daily_pnl=D(0))
        api.reconcile.return_value = (10000, 10000)
        api.authorize.return_value = safety.quote_limits({})
        sh = Mock(env="PAPER")
        sh.read.return_value = self.cfg
        for side, bid, ask in [
            ("BUY", "100", "100.20"),
            ("BUY", "100", "100.20"),
            ("SELL", "100", "100.31"),
            ("BUY", "100.4", "100.4"),
            ("SELL", "99.6", "99.6"),
        ]:
            api.quotes.return_value = (D(bid), D(ask))
            self.assertFalse(
                main.submit(
                    self.j, api, sh, self.cfg, "BBB", 1, side, "b", 1, (100, 100), NOW
                )
            )
        api.send.assert_not_called()
        self.assertEqual(
            self.j.all("select side,metric,n from quote_drops order by side,metric"),
            [
                ("BUY", "drift", 1),
                ("BUY", "spread", 2),
                ("SELL", "drift", 1),
                ("SELL", "spread", 1),
            ],
        )
        self.assertIn(
            "BBB BUY spread=0.002 limit=0.001 count=2",
            self.j.all("select info from events")[1][0],
        )
        self.assertFalse(self.j.all("select ref from orders where ref='b'"))
        self.assertEqual(safety.prices((100, 100), (100, D("100.20")), "SELL"), 100)
        for side, px in [
            ("BUY", "100.30"),
            ("SELL", "99.70"),
            ("BUY", "90"),
            ("SELL", "110"),
        ]:
            self.assertEqual(safety.prices((100, 100), (D(px), D(px)), side), 100)

    def test_ack_and_stop(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch("safety.HOME", Path(d)),
            patch.dict(os.environ, {}, clear=True),
        ):
            for fn, args in [
                (main.main, ["main.py", "PAPER", "run", "--arm", "ENABLE-PAPER"]),
                (live_control.watch, ["live_control.py", "--arm", "ENABLE-LIVE"]),
            ]:
                with (
                    patch("sys.argv", args),
                    self.assertRaisesRegex(SystemExit, "ACK_SINGLE_HOST"),
                ):
                    fn()
            os.environ["ACK_SINGLE_HOST"] = "YES"
            safety.require_host_ack()
            with patch("safety.Path.home", return_value=Path(d)):
                self.assertEqual(
                    safety.stop_path("PAPER"), Path(d) / ".nextgentrading/PAPER/STOP"
                )

    def test_stale_tmp_and_custom_limits(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch("safety.HOME", Path(d)),
            patch("safety.machine", return_value="test"),
            patch("manage.settings", return_value=self.cfg),
            patch(
                "sys.argv", ["manage.py", "PAPER", "approve", "--version", self.cfg[2]]
            ),
            patch("builtins.print"),
        ):
            (Path(d) / "PAPER.limits.tmp").write_text("stale")
            (Path(d) / "PAPER.limits.json").write_text('{"buy_spread":"0.004"}')
            manage.main()
            thresholds = safety.authorize(self.cfg, "PAPER", "BUY", "ABC")
            self.assertEqual(
                thresholds,
                dict(buy_spread=D(".004"), sell_spread=D(".003"), drift=D(".003")),
            )
            self.assertEqual(
                safety.prices(
                    (100, 100),
                    (100, D("100.35")),
                    "BUY",
                    limits={**thresholds, "drift": D(".004")},
                ),
                100,
            )
