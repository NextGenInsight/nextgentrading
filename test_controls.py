from unittest import TestCase
from unittest.mock import Mock, patch
from live_control import state
from sheets import LiveControls
from engine import validate, permitted, decide, book
from layout import rows
from decimal import Decimal as D
from main import submit
from journal import Journal, day, now


class SwitchTest(TestCase):
    def config(self, trade="Y", pause="N", sell="Y"):
        data = rows("LIVE")
        m = data["Master"]
        r = data["Rules"]
        m.append(["Y", "ABC", 1, 1, 1, 5, "Rebound"])
        for i, val in [
            (3, trade),
            (4, pause),
            (5, sell),
            (15, 100),
            (16, 2),
            (17, 1000),
        ]:
            r[i - 1][1] = val
        return validate("LIVE", m, r)

    def test_switch_matrix(self):
        for trade in "YN":
            for pause in "YN":
                for sell in "YN":
                    cfg = self.config(trade, pause, sell)
                    self.assertEqual(
                        permitted(cfg[2], cfg, "BUY", True),
                        trade == "Y" and pause == "N",
                    )
                    self.assertEqual(
                        permitted(cfg[2], cfg, "SELL", True),
                        trade == "Y" and sell == "Y",
                    )
                    for side in ["BUY", "SELL"]:
                        self.assertFalse(permitted(cfg[2], cfg, side, False))
                    self.assertNotEqual(state(cfg, False, True), "READY")
                    self.assertNotEqual(state(cfg, True, False), "READY")

    def test_pause(self):
        c, stocks, v = self.config("Y", "Y", "Y")
        b = book(
            [(day() + " 10:00:00", "ABC", "BUY", 1, "100", "0", "e", "r", v, "90")],
            day(),
        )
        for price, expected in [(105, "SELL"), (95, "WAIT")]:
            self.assertEqual(
                decide(
                    c,
                    stocks["ABC"],
                    b,
                    [(102, 95, 96)] * 4,
                    D(price),
                    D(price),
                    100,
                    900,
                    0,
                    1,
                    day() + " 11:00:00",
                )[0],
                expected,
            )
        self.assertEqual(
            decide(
                c,
                stocks["ABC"],
                book([], day()),
                [(105, 101, 103), (103, 100, 101), (102, 99, 100), (102, 99, 102)],
                101,
                102,
                0,
                500,
                0,
                0,
                "t",
            )[0],
            "WAIT",
        )

    def test_last_read(self):
        j = Journal(":memory:", "mock")
        self.addCleanup(j.db.close)
        j.put("insert into equity values(?,?,?)", day(), 10000, 10000)
        api = Mock(armed=True)
        api.reconcile.return_value = (10000, 10000)
        live = Mock(env="LIVE", url="live")
        paper = Mock(env="PAPER", url="paper")
        stop = Mock()
        stop.exists.return_value = False
        sh = LiveControls(live, paper, stop)
        with (
            patch.object(sh, "paper_off"),
            patch.object(live, "read", return_value=self.config(pause="Y")),
        ):
            with self.assertRaisesRegex(ValueError, "CONFIG changed"):
                submit(
                    j,
                    api,
                    sh,
                    self.config(),
                    "ABC",
                    1,
                    "BUY",
                    "ref",
                    1,
                    (90, 91),
                    now(),
                )
        with patch.object(sh, "paper_off", side_effect=ValueError("PAPER ON")):
            with self.assertRaisesRegex(ValueError, "PAPER ON"):
                submit(
                    j,
                    api,
                    sh,
                    self.config(),
                    "ABC",
                    1,
                    "BUY",
                    "ref",
                    1,
                    (90, 91),
                    now(),
                )
        api.send.assert_not_called()
        self.assertFalse(j.all("select * from orders"))

    def test_interlock(self):
        live = Mock(env="LIVE", url="live")
        paper = Mock(env="PAPER", url="paper")
        stop = Mock()
        sh = LiveControls(live, paper, stop)
        paper.read.return_value = self.config()
        with self.assertRaisesRegex(ValueError, "PAPER ON"):
            sh.read()
        paper.read.return_value = self.config(trade="N")
        stop.exists.return_value = True
        with self.assertRaisesRegex(ValueError, "LOCAL STOP"):
            sh.read()
        stop.exists.return_value = False
        self.assertIs(sh.read(), live.read.return_value)
        paper.read.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            sh.read()
        paper.write.assert_not_called()
        with self.assertRaisesRegex(ValueError, "distinct"):
            LiveControls(live, Mock(env="PAPER", url="live"), stop)
