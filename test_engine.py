import unittest
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import Mock
from engine import validate, book, basis, scenarios, permitted, decide
from layout import rows
from journal import Journal, day, now
from main import submit, cycle
from template import decorate


class Test(unittest.TestCase):
    def setUp(self):
        self.data = rows("PAPER")
        self.m = self.data["Master"]
        self.r = self.data["Rules"]
        self.m.append(["Y", "ABC", 2, 2, 20, 20, "Rebound"])
        self.r[2][1] = "Y"
        self.r[3][1] = "N"
        self.r[14][1] = 100
        self.r[15][1] = 2
        self.r[16][1] = 5000
        self.j = Journal(":memory:", "mock")
        self.addCleanup(self.j.db.close)
        self.j.put("insert into equity values(?,?,?)", day(), 10000, 10000)

    def cfg(self):
        return validate("PAPER", self.m, self.r)

    def test_pause_between_decision_and_send(self):
        config = self.cfg()
        self.r[3][1] = "Y"
        api = Mock(armed=True)
        api.reconcile.return_value = (10000, 10000)
        sh = Mock()
        sh.read.return_value = self.cfg()
        with self.assertRaisesRegex(ValueError, "CONFIG changed"):
            submit(self.j, api, sh, config, "ABC", 2, "BUY", "ref", 1, (90, 91), now())
        api.send.assert_not_called()
        self.assertFalse(permitted(self.cfg()[2], self.cfg(), "BUY", True))
        self.assertTrue(permitted(self.cfg()[2], self.cfg(), "SELL", True))

    def test_read_only(self):
        self.assertFalse(permitted(self.cfg()[2], self.cfg(), "BUY", False))

    def test_duplicate_symbol(self):
        self.m.append(self.m[-1])
        with self.assertRaises(ValueError):
            self.cfg()

    def test_bad_rule(self):
        for bad in ["=2+2", True, -1, None, 0.2]:
            self.r[12][1] = bad
            with self.assertRaises(ValueError):
                self.cfg()

    def test_environment(self):
        with self.assertRaises(ValueError):
            validate("LIVE", self.m, self.r)

    def test_items(self):
        self.assertTrue(all(x[3] == "PASS" for x in scenarios(self.cfg())))

    def test_fifo(self):
        def f(side, n, p, fee, ref):
            return (day() + " 10:00:00", "ABC", side, n, p, fee, "id", ref, "v", 99)

        fills = [f("BUY", 1, 100, 1, "r"), f("BUY", 2, 103, 2, "r")]
        b = book(fills, day())
        self.assertEqual(b["streak"], 1)
        self.assertEqual(b["avg"], 102)
        self.assertEqual(basis(b, 2), 205)
        b = book(fills + [f("SELL", 2, 120, 1, "z")], day())
        self.assertEqual(b["records"][-1][6], 34)
        self.assertEqual(b["cost"], 104)
        self.assertFalse(b["streak"])

    def test_first_buy(self):
        c, stocks, _ = self.cfg()
        args = [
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
        ]
        self.assertEqual(decide(*args)[:2], ("BUY", "Rebound"))
        c["loss"] = 0
        self.assertEqual(decide(*args)[0], "WAIT")

    def test_exactly_once(self):
        api = Mock(armed=True)
        api.reconcile.return_value = (10000, 10000)
        api.cache = {"ABC": [SimpleNamespace(conId=1)]}
        api.quotes.return_value = (100, D("100.01"))
        api.authorize.return_value = None
        api.send.return_value = 5
        sh = Mock()
        sh.read.return_value = self.cfg()
        args = (
            self.j,
            api,
            sh,
            self.cfg(),
            "ABC",
            2,
            "BUY",
            "ref",
            90,
            (100, D("100.01")),
            now(),
        )
        submit(*args)

        with self.assertRaisesRegex(ValueError, "PENDING same symbol"):
            submit(*args)
        api.send.assert_called_once()
        f = ("ref", "id", "ABC", "BUY", 1, D(100), D(1), day() + " 10:00:00", 1)
        self.j.record(*f)
        self.j.record(*f)
        self.assertEqual(self.j.all("select state from orders"), [("Partial",)])
        self.j.record("ref", "id2", *f[2:])
        self.assertEqual(self.j.all("select state from orders"), [("Filled",)])
        self.assertEqual(self.j.book("ABC")["qty"], 2)
        data = self.j.reports(
            self.cfg(),
            [["ABC", 2, 202, 105, 210, 8, None, None, 1, "Test"]],
            dict(
                mode="MOCK",
                buy="Paused",
                equity=10000,
                cash=9798,
                pending=0,
                status="OPEN",
                data="MOCK",
            ),
        )
        self.assertEqual(data["'Daily'!A3"][0][2], 2)

    def test_offline_cycle(self):
        self.m[-1][0] = "N"
        sh = Mock()
        api = Mock(armed=False)
        api.reconcile.return_value = (10000, 10000)
        cycle(self.j, api, sh, self.cfg())
        self.assertEqual(sh.write.call_args.args[0]["Dashboard!B3:B14"][0], ["MONITOR"])
        api.send.assert_not_called()

    def test_template(self):
        for e in ("PAPER", "LIVE"):
            data = rows(e)
            self.assertEqual(len(data), 14)
            req = decorate({k: i for i, k in enumerate(data)}, e, True)
            self.assertTrue(all(len(x) == 1 for x in req))
            self.assertEqual(
                validate(e, data["Master"], data["Rules"])[0]["pause"], "Y"
            )

    def test_inline_guides(self):
        for env in ("LIVE", "PAPER"):
            data = rows(env)
            ids = {k: i for i, k in enumerate(data)}
            req = decorate(ids, env, True)
            cells = {}
            for action in req:
                if "updateCells" not in action:
                    continue
                update = action["updateCells"]
                address = update["start"]
                key = (address["sheetId"], address["rowIndex"], address["columnIndex"])
                cell = update["rows"][0]["values"][0]
                self.assertNotIn(key, cells)
                cells[key] = cell["userEnteredValue"]
                for run in cell.get("textFormatRuns", []):
                    self.assertEqual(run["format"].get("fontSize", 9), 9)
            for name, col in [("Master", 8), ("Rules", 5)]:
                sid = ids[name]
                self.assertFalse(any(i == sid and c == col - 1 for i, r, c in cells))
                self.assertEqual(cells[sid, 0, col], {"stringValue": name + " Guide"})
            for row in range(2, len(data["Rules"])):
                self.assertEqual(
                    cells[ids["Rules"], row, 6], {"formulaValue": f"=Rules!B{row + 1}"}
                )
