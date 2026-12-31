import sqlite3, tempfile, unittest
from pathlib import Path
from unittest.mock import patch, Mock
from decimal import Decimal as D
from journal import Journal
import fill_notify


class Receipts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        self.j = Journal(self.path, ["PAPER", "mock"])
        self.addCleanup(self.j.db.close)
        self.j.put(
            "insert into orders values('t','NVDA','BUY',3,'Unconfirmed','ref',1,'v',1,1)"
        )
        self.f = (
            "ref",
            "e1",
            "NVDA",
            "BUY",
            1,
            D("123.45"),
            D("0.25"),
            "2026-12-24 10:30:01",
            1,
        )

    def test_transport_format(self):
        # Same single-line allowlist used by the private Telegram relay.
        pattern = r"^\[(LIVE|PAPER|TEST)\] [A-Za-z0-9가-힣 ._:/()+$,·-]{1,250}\Z"
        for env in ("PAPER", "LIVE"):
            msg = fill_notify.receipt(
                env, self.f[7], "ABC", "SELL", 10, D("150.25"), 10, 10,
                held=3, profits=(D("4.25"), D("-2.75")),
            )
            self.assertIn("1,502.50$", msg)
            self.assertIn("평단 +4.25$ · FIFO -2.75$", msg)
            self.assertRegex(msg, pattern)
            self.assertNotRegex(msg + "\n", pattern)

    def test_partial(self):
        self.j.record(*self.f)
        self.j.record(*self.f)
        self.j.record("ref", "e2", "NVDA", "BUY", 2, D("123.47"), *self.f[6:])
        rows = self.j.all("select message from fill_outbox order by rowid")
        self.assertEqual(len(rows), 2)
        self.assertIn("NVDA 매수 부분체결", rows[0][0])
        self.assertIn("보유 총 1주 / 123.45$", rows[0][0])
        self.assertIn("총 246.94$", rows[1][0])
        self.assertIn("보유 총 3주 / 370.41$", rows[1][0])
        self.assertIn("2주 / 123.47$", rows[1][0])

    def test_position_across_orders(self):
        self.j.put("update orders set n=10 where ref='ref'")
        self.j.record("ref", "old", "NVDA", "BUY", 10, D("141"), *self.f[6:])
        self.j.put("insert into orders values('t','NVDA','BUY',5,'Unconfirmed','next',2,'v',1,1)")
        ts = "2026-12-28 12:00:00"
        self.j.record("next", "new", "NVDA", "BUY", 5, D("150.25"), D(1), ts, 1)
        self.assertEqual(self.j.all("select message from fill_outbox where eid='new'")[0][0],
                         "[PAPER] NVDA 매수 전량체결 / 5주 / 150.25$ / 총 751.25$ "
                         "(수수료 제외) / 보유 총 15주 / 2,253.75$ / 2026-12-28 12:00:00 ET")

    def test_partial_sell_profit(self):
        self.j.record(*self.f)
        self.j.record("ref", "e2", "NVDA", "BUY", 2, D("120"), *self.f[6:])
        self.j.put("insert into orders values('t','NVDA','SELL',3,'Unconfirmed','sell',2,'v',1,1)")
        def sell(eid, shares, price):
            self.j.record("sell", eid, "NVDA", "SELL", shares, D(price), D(".25"), "2026-12-24 10:31:01", 1)
        sell("s1",1,"123")
        sell("s1",1,"123")
        sell("s2",2,"120")
        rows = [r[0] for r in self.j.all("select message from fill_outbox order by rowid")]
        self.assertEqual(len(rows),4)
        self.assertNotIn("순손익",rows[0])
        self.assertIn("평단 +1.43$",rows[2])
        self.assertIn("FIFO -0.95$",rows[2])
        self.assertIn("보유 총 2주 / 246$",rows[2])
        self.assertIn("평단 -2.88$",rows[3])
        self.assertIn("FIFO -0.50$",rows[3])
        self.assertIn("보유 총 0주 / 0$",rows[3])
        self.assertEqual(fill_notify.signed_usd(D("-0.001")), "0.00")
        self.assertEqual(fill_notify.signed_usd(D("1.005")), "+1.01")

    def test_missing_cost(self):
        self.j.put("update orders set side='SELL'")
        self.j.record(*self.f[:3], "SELL", *self.f[4:])
        self.assertIn("원가 확인 필요", self.j.all("select message from fill_outbox")[0][0])
        self.assertEqual(self.j.all("select count(*) from fills")[0][0], 1)

    def test_sell(self):
        msg = fill_notify.receipt(
            "LIVE", self.f[7], "TSLA", "SELL", 5, D("124.125"), 5, 5
        )
        self.assertIn("[LIVE] TSLA 매도 전량체결", msg)
        self.assertIn("5주 / 124.13$", msg)
        self.assertIn("총 620.63$", msg)

    @patch("fill_notify.subprocess.run")
    def test_restart(self, run):
        self.j.record(*self.f)
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        run.return_value = Mock(returncode=1, stdout="FAIL")
        self.assertFalse(fill_notify.deliver(db, "LIVE"))
        self.assertTrue(fill_notify.deliver(db, "PAPER"))
        self.assertFalse(fill_notify.deliver(db, "PAPER"))
        self.j.put("update fill_outbox set retry=0")
        run.return_value = Mock(returncode=0, stdout="OK\n")
        self.assertTrue(fill_notify.deliver(db, "PAPER"))
        self.j.record(*self.f)
        self.assertFalse(fill_notify.deliver(db, "PAPER"))
        self.assertEqual(run.call_count, 2)

    def test_rollback(self):
        with self.assertRaises(ValueError):
            self.j.record(*self.f[:4], 4, *self.f[5:])
        self.assertFalse(self.j.all("select * from fill_outbox"))
