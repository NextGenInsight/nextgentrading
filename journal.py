"""One private append-only execution journal per installation."""

import json
from pathlib import Path
import fill_notify
import sqlite3
from datetime import datetime, timedelta
from decimal import Decimal as D
from zoneinfo import ZoneInfo

from engine import book, check, scenarios, version

ET = ZoneInfo("America/New_York")


def now():
    return datetime.now(ET)


def stamp():
    return now().strftime("%Y-%m-%d %H:%M:%S")


def day():
    return stamp()[:10]


class Journal:
    def __init__(self, path, identity):
        self.quarantine = set()
        self.error_times = {}
        self._raw = {}
        self.db = sqlite3.connect(path)
        self.db.executescript("""
  create table if not exists fill_outbox(eid text primary key,env text,message text,attempts integer default 0,retry real default 0,sent real);
  create table if not exists evidence(ref primary key,state,qty);
  create table if not exists order_expiry(ref primary key,expiry text);
  create table if not exists limits_log(ref primary key,price,tif);
  create table if not exists binding(identity text primary key);
  create table if not exists settings(ts,ver,config);
  create table if not exists quote_drops(s text,side text,metric text,n integer,primary key(s,side,metric));
  create table if not exists events(ts,event,info);
  create table if not exists decisions(ts,s,price,bid,qty,side,reason,ver,ref primary key,net,bar);
  create table if not exists orders(ts,s,side,n,state,ref primary key,perm,ver,low,cid);
  create table if not exists fills(ts,s,side,n,price,fee,eid primary key,ref,ver,low);
  create table if not exists equity(day primary key,start,last);
  create table if not exists daily(day,s,bought,sold,fees,net,qty,pnl,value,status,equity,primary key(day,s));
  """)
        if not self.all("select * from binding"):
            self.put("insert into binding values(?)", version(identity))
        check(
            self.all("select * from binding") == [(version(identity),)],
            "ACCOUNT binding",
        )

        self.notify_env = (
            identity[0]
            if isinstance(identity, (list, tuple))
            and identity
            and identity[0] in ("LIVE", "PAPER")
            else None
        )
        self.wake = None
        if (
            self.notify_env
            and Path(path).name == "journal.sqlite3"
            and fill_notify.TRANSPORT.is_file()
        ):
            self.wake = fill_notify.start(Path(path).resolve(), self.notify_env)

    def all(self, q, *a):
        return self.db.execute(q, a).fetchall()

    def put(self, q, *a):
        with self.db:
            self.db.execute(q, tuple(str(x) if isinstance(x, D) else x for x in a))

    def log(self, event, msg):
        self.put("insert into events values(?,?,?)", stamp(), event, msg)

    def raw(self, kind, key, fields):
        value = json.dumps(fields, default=str)
        if self._raw.get((kind, key)) != value:
            self.log(kind, f"{key} {value}")
            self._raw[kind, key] = value

    def drop(self, s, side, metric, value, limit):
        with self.db:
            self.db.execute(
                """insert into quote_drops values(?,?,?,1)
                on conflict(s,side,metric) do update set n=n+1""",
                (s, side, metric),
            )
            count = self.all(
                "select n from quote_drops where s=? and side=? and metric=?",
                s,
                side,
                metric,
            )[0][0]
            self.db.execute(
                "insert into events values(?,?,?)",
                (
                    stamp(),
                    "QUOTE DROP",
                    f"{s} {side} {metric}={value} limit={limit} count={count}",
                ),
            )

    def settings(self, config):
        c, stocks, v = config
        last = self.all("select ver from settings order by rowid desc limit 1")
        if last != [(v,)]:
            self.put(
                "insert into settings values(?,?,?)",
                stamp(),
                v,
                json.dumps(c | stocks, default=str),
            )

    def history(self):
        before = {}
        out = []
        for ts, v, raw in self.all("select * from settings order by rowid"):
            val = json.loads(raw)
            for key in sorted(set(before) | set(val)):
                if before.get(key) != val.get(key):
                    out.append(
                        [
                            ts,
                            v,
                            key,
                            str(before.get(key, "")),
                            str(val.get(key, "")),
                            "Validated",
                        ]
                    )
            before = val
        return out[::-1]

    def book(self, s):
        return book(
            self.all("select * from fills where s=? order by ts,rowid", s), day()
        )

    def record(self, ref, eid, s, side, n, p, fee, ts, cid):
        order = self.all("select s,side,n,ver,low,cid from orders where ref=?", ref)
        check(
            order
            and order[0][:2] == (s, side)
            and order[0][-1] == cid
            and n > 0
            and p > 0
            and fee >= 0,
            "RECONCILE unknown fill",
        )
        fields = (ts, s, side, n, str(p), str(fee), eid, ref, *order[0][3:5])
        old = self.all("select * from fills where eid=?", eid)
        if old:
            check(old == [fields], "RECONCILE changed execution")
            return
        with self.db:
            self.db.execute("insert into fills values(?,?,?,?,?,?,?,?,?,?)", fields)
            count = self.all("select sum(n) from fills where ref=?", ref)[0][0]
            check(count <= order[0][2], "RECONCILE overfill")
            self.db.execute(
                "update orders set state=? where ref=?",
                ("Filled" if count == order[0][2] else "Partial", ref),
            )

            if self.notify_env:
                # Use only fills through this execution, including earlier partial fills.
                held = self.all(
                    "select sum(case side when 'BUY' then n else -n end) "
                    "from fills where s=? and ts<=?", s, ts
                )[0][0]
                profits = None
                if side == "SELL":
                    try:
                        profits = self.book(s)["sale_profits"][eid]
                    except ValueError as exc:
                        # Keep the broker fill even if an earlier purchase has not arrived.
                        # Regular position reconciliation still checks the complete book.
                        if str(exc) != "RECONCILE short":
                            raise
                msg = fill_notify.receipt(
                    self.notify_env, ts, s, side, n, p, count, order[0][2],
                    held=held if held >= 0 else None, profits=profits,
                )
                self.db.execute(
                    "insert into fill_outbox(eid,env,message) values(?,?,?)",
                    (eid, self.notify_env, msg),
                )
        if self.wake:
            self.wake.set()

    def reports(self, config, portfolio, totals):
        c, stocks, v = config
        fills = sorted(
            [
                f
                for (s,) in self.all("select distinct s from fills")
                for f in self.book(s)["records"]
            ],
            key=lambda f: f[0],
            reverse=True,
        )
        for i, (s, n, cost, bid, value, pnl, *_) in enumerate(portfolio):
            if pnl is None:
                continue
            f = [x for x in fills if x[1] == s and x[0][:10] == day()]
            if not f and not n:
                continue
            self.put(
                "insert or replace into daily values(?,?,?,?,?,?,?,?,?,?,?)",
                day(),
                s,
                *[sum(x[3] for x in f if x[2] == side) for side in ["BUY", "SELL"]],
                sum(x[5] for x in f),
                sum(x[6] for x in f),
                n,
                pnl,
                value,
                totals["status"],
                None,
            )
        self.put("update daily set equity=null where day=?", day())
        self.put(
            "update daily set equity=? where rowid=(select min(rowid) from daily where day=?)",
            totals["equity"],
            day(),
        )
        daily = self.all("select * from daily order by day desc,s")
        perf = []
        t = now().date()
        for name, date in [
            ("Today", t),
            ("Week", t - timedelta(days=t.weekday())),
            ("Month", t.replace(day=1)),
            ("Year", t.replace(month=1, day=1)),
            ("All", ""),
        ]:
            f = [x for x in fills if x[0][:10] >= str(date)]
            sales = {}
            for x in f:
                if x[2] == "SELL":
                    sales[x[8]] = sales.get(x[8], 0) + x[6]
            peak = dd = D(0)
            for a, z in self.all(
                "select start,last from equity where day>=? order by day", str(date)
            ):
                for amount in (D(a), D(z)):
                    peak = max(peak, amount)
                    if peak:
                        dd = max(dd, (peak - amount) / peak * 100)
            perf.append(
                [
                    name,
                    sum(sales.values()),
                    sum(x[5] for x in f),
                    len(sales),
                    100 * sum(x > 0 for x in sales.values()) / len(sales)
                    if sales
                    else "",
                    sum(x[5] for x in portfolio)
                    if all(x[5] is not None for x in portfolio)
                    else "",
                    dd,
                ]
            )
        for idx in (1, 9):
            for label in sorted({x[idx] for x in fills}):
                f = [x for x in fills if x[idx] == label]
                perf.append(
                    [
                        label,
                        sum(x[6] for x in f),
                        sum(x[5] for x in f),
                        len({x[8] for x in f if x[2] == "SELL"}),
                    ]
                )

        def numeric(line, cols):
            return [
                D(x) if i in cols and x is not None else x for i, x in enumerate(line)
            ]

        cutoff = (now() - timedelta(days=int(c["days"]))).strftime("%Y-%m-%d %H:%M:%S")
        decisions = [
            numeric(x, [2, 3, 9])
            for x in self.all(
                "select * from decisions where ts>=? order by ts desc,s limit 998",
                cutoff,
            )
        ]
        dash = [
            totals["mode"],
            stamp(),
            v,
            totals["buy"],
            totals["equity"],
            totals["cash"],
            totals["pending"],
            totals["status"],
            totals["data"],
            perf[0][1],
            perf[0][5],
            sum(x[2] for x in portfolio),
        ]
        data = {
            "Portfolio": portfolio,
            "Performance": perf,
            "Daily": [numeric(x, [4, 5, 7, 8, 10]) for x in daily],
            "Decision Log": decisions,
            "Orders": self.all(
                "select ts,s,side,n,state,ref,perm,ver from orders order by rowid desc limit 998"
            ),
            "Fills": fills,
            "System Log": self.all(
                "select * from events where ts>=? order by rowid desc limit 998",
                str(t - timedelta(days=30)),
            ),
            "Rule Test": scenarios(config),
            "Change History": self.history(),
        }
        from layout import headers

        output = {"Dashboard!B3:B14": [[x] for x in dash]}
        for k, lines in data.items():
            width = len(headers[k].split("|"))
            size = (
                22
                if k == "Portfolio"
                else 998
                if k in ("System Log", "Decision Log")
                else min(998, len(lines) + 1)
            )
            output["'" + k + "'!A3"] = [
                list(x) + [""] * (width - len(x)) for x in lines[:998]
            ] + [[""] * width] * max(0, size - len(lines))
        points = self.all("select day,last from equity order by day desc limit 998")
        output["Performance!J3"] = [
            [d, D(amount), sum(x[6] for x in fills if x[0][:10] == d)]
            for d, amount in reversed(points)
        ]
        return output
