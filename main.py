"""One process per account, explicitly armed on the command line."""

import argparse
import csv
import fcntl
import json
import os
import time
from decimal import Decimal as D
from pathlib import Path

from broker import Broker
from engine import basis, check, decide, permitted, scenarios, version
from journal import Journal, day, now, stamp
from layout import spec
from sheets import Sheets, LiveControls


def submit(j, api, sh, config, s, n, side, ref, low, quote, end):
    c, stocks, v = config
    equity, cash = api.reconcile(j)
    start = D(j.all("select start from equity where day=?", day())[0][0])
    check(
        side != "BUY"
        or (
            max(0, start - equity) < c["loss"]
            and cash >= (quote[1] * n + c["fee"]) * (1 + c["buffer"] / 100)
        ),
        "ACCOUNT limits",
    )
    current = sh.read()
    check(permitted(v, current, side, api.armed), "CONFIG changed before send")
    check(
        0 <= (now() - end).total_seconds() < 60 and api.quotes(s) == quote,
        "DATA quote changed",
    )
    # A durable reservation before transmission prevents replay on timeout/restart.
    j.put(
        "insert into orders values(?,?,?,?,?,?,?,?,?,?)",
        stamp(),
        s,
        side,
        n,
        "Unconfirmed",
        ref,
        None,
        v,
        low,
        api.cache[s][0].conId,
    )
    perm = api.send(s, n, side, ref)
    j.put("update orders set perm=? where ref=?", perm, ref)
    j.log("ORDER", ref)


def cycle(j, api, sh, config):
    c, stocks, v = config
    j.settings(config)
    check(all(x[3] == "PASS" for x in scenarios(config)), "CONFIG tests")
    eq, cash = api.reconcile(j)
    j.put("insert or ignore into equity values(?,?,?)", day(), eq, eq)
    j.put("update equity set last=? where day=?", eq, day())
    loss = max(0, D(j.all("select start from equity where day=?", day())[0][0]) - eq)
    attempts = j.all(
        "select count(*) from orders where side='BUY' and substr(ts,1,10)=?", day()
    )[0][0]
    symbols = set(stocks) | {
        s for (s,) in j.all("select distinct s from fills") if j.book(s)["qty"]
    }
    books = {s: j.book(s) for s in sorted(symbols)}
    total = sum(x["cost"] for x in books.values())
    active = [s for s, b in books.items() if b["qty"] or stocks.get(s, ["N"])[0] == "Y"]
    for s in active:
        api.subscribe(s, j)
    api.ib.sleep(1)
    mode = "ARMED" if api.armed and c["trade"] == "Y" else "MONITOR"
    buying = (
        "Paused"
        if c["pause"] == "Y"
        else "Blocked"
        if mode != "ARMED"
        or not active
        or loss >= c["loss"]
        or attempts >= c["orders"]
        or not c["exposure"]
        else "Enabled"
    )
    status = "IDLE"
    feed = "—"
    portfolio = []
    for s, b in books.items():
        n = b["qty"]
        cost = b["cost"]
        stock = stocks.get(s, ("N", 1, 1, 0, 0))
        if s not in active:
            portfolio.append([s, 0, 0, None, 0, 0, None, None, 0, "Disabled"])
            continue
        bounds = api.cache[s][3]
        if not bounds or not bounds[0] <= now() < bounds[1]:
            if status != "PENDING":
                status = "CLOSED"
            old = j.all(
                "select value,pnl from daily where s=? order by day desc limit 1", s
            )
            mark = api.closing_price(s)
            if mark:
                status = "CLOSE CHECKED" if status != "PENDING" else status
                old = [(mark * n, mark * n - cost)]
            else:
                status = "PENDING"
            if n and not old:
                raise ValueError("DATA no closing mark")
            value, pnl = map(D, old[0]) if n else (0, 0)
            portfolio.append(
                [
                    s,
                    n,
                    cost,
                    None,
                    value,
                    pnl,
                    None,
                    None,
                    b["streak"],
                    "Regular close" if mark else "Last mark",
                ]
            )
            continue
        status = "OPEN"
        feed = "REAL-TIME"
        bid, ask = api.quotes(s)
        q = min(n, stock[2])
        target = (basis(b, q) + stock[3] + c["fee"]) / q if q else None
        drop = b["avg"] * (1 - c["drop"] / 100) if b["avg"] else None
        reason = "Await next bar"
        if (
            (now() - bounds[0]).total_seconds() >= 1200
            and now().minute % 5 == 0
            and now().second >= 3
        ):
            bars, end = api.bars(s)
            key = end.strftime("%Y-%m-%d %H:%M:%S")
            ref = "NG" + version([sh.env, s, key])
            if not j.all("select ref from decisions where ref=?", ref):
                bid, ask = api.quotes(s)
                side, reason, net = decide(
                    c, stock, b, bars, bid, ask, total, cash, loss, attempts, key
                )
                action = side if mode == "ARMED" or side == "WAIT" else "SIM " + side
                j.put(
                    "insert into decisions values(?,?,?,?,?,?,?,?,?,?,?)",
                    stamp(),
                    s,
                    bars[-1][2],
                    bid,
                    n,
                    action,
                    reason,
                    v,
                    ref,
                    net,
                    key,
                )
                if side != "WAIT" and mode == "ARMED":
                    submit(
                        j,
                        api,
                        sh,
                        config,
                        s,
                        stock[1] if side == "BUY" else q,
                        side,
                        ref,
                        bars[-1 if reason == "Follow-up" else -2][1],
                        (bid, ask),
                        end,
                    )
                    sh.write(
                        {
                            "Dashboard!B3:B6": [
                                ["ORDER SENT"],
                                [stamp()],
                                [v],
                                ["Await reconciliation"],
                            ]
                        }
                    )
                    return
        portfolio.append(
            [
                s,
                n,
                cost,
                bid,
                n * bid,
                n * bid - cost,
                target,
                drop,
                b["streak"],
                reason,
            ]
        )
    if status != "OPEN":
        buying = "Paused" if c["pause"] == "Y" else "Blocked"
    totals = dict(
        mode=mode, buy=buying, equity=eq, cash=cash, pending=0, status=status, data=feed
    )
    sh.write(j.reports(config, portfolio, totals))


def run(args, sh, j, account):
    armed = args.arm is not None
    check(not armed or args.arm == "ENABLE-" + args.env, "ACCOUNT confirmation")
    while True:
        api = None
        try:
            config = sh.read()
            api = Broker(
                args.env,
                account,
                int(os.environ["IB_PORT"]),
                int(os.getenv("IB_CLIENT", "72")),
                armed,
            )
            start = day()
            while start == day():
                cycle(j, api, sh, config)
                if args.once:
                    return
                api.ib.sleep(min(25, 304 - time.time() % 300))
                config = sh.read()
        except Exception as e:
            msg = (
                str(e)
                if isinstance(e, ValueError)
                and str(e).startswith(
                    ("CONFIG", "DATA", "ACCOUNT", "PENDING", "RECONCILE", "SYNC")
                )
                else type(e).__name__
            )
            j.log("BLOCKED", msg)
            print(stamp(), msg, flush=True)
            try:
                sh.write(
                    {
                        "Dashboard!B3:B6": [["BLOCKED"], [stamp()], [msg], ["Blocked"]],
                        "System Log!A3": j.all(
                            "select * from events order by rowid desc limit 998"
                        ),
                    }
                )
            except Exception:
                print("SYNC offline", flush=True)
            if args.once:
                raise SystemExit(1)
            time.sleep(25)
        finally:
            if api:
                api.close()


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument("env", choices=["PAPER", "LIVE"])
    p.add_argument(
        "command",
        choices=["init", "test", "run", "export", "compare", "promote", "restore"],
    )
    p.add_argument("--arm")
    p.add_argument("--once", action="store_true")
    p.add_argument("--version")
    args = p.parse_args()
    env = args.env
    sid = os.environ[env + "_SHEET"]
    key = os.environ["GOOGLE_APPLICATION_CREDENTIALS"]
    check(
        sid != os.getenv(("LIVE" if env == "PAPER" else "PAPER") + "_SHEET"),
        "CONFIG shared file",
    )
    sh = Sheets(env, key, sid)
    if args.command == "init":
        return sh.init()
    cfg = sh.read()
    if args.command == "test":
        tests = scenarios(cfg)
        sh.write({"'Rule Test'!A3": tests})
        print(tests)
        return
    account = os.environ[env + "_ACCOUNT"]
    root = Path.home() / ".nextgentrading" / env
    root.mkdir(parents=True, exist_ok=True)
    lock = (root / "run.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    j = Journal(root / "journal.sqlite3", [env, sid, account])
    if args.command == "run":
        if env == "LIVE" and args.arm:
            sh = LiveControls(
                sh, Sheets("PAPER", key, os.environ["PAPER_SHEET"]), root / "STOP"
            )
        return run(args, sh, j, account)
    if args.command == "export":
        for table in [
            "daily",
            "decisions",
            "orders",
            "fills",
            "events",
            "settings",
            "equity",
        ]:
            with (root / (table + ".csv")).open("w", newline="") as f:
                cursor = j.db.execute("select * from " + table)
                writer = csv.writer(f)
                writer.writerow([x[0] for x in cursor.description])
                writer.writerows(cursor)
        print(root)
        return
    check(cfg[0]["trade"] == "N", "CONFIG disable trading first")
    if args.command == "restore":
        record = j.all("select config from settings where ver=?", args.version)
        check(record, "CONFIG unknown version")
        source = json.loads(record[0][0])
        for k, v, *_ in spec:
            if type(v) != str:
                source[k] = D(source[k])
    else:
        check(env == "LIVE", "CONFIG destination")
        other = Sheets("PAPER", key, os.environ["PAPER_SHEET"]).read()
        source = other[0]
        check(all(t[3] == "PASS" for t in scenarios(other)), "CONFIG tests")
    patch = {}
    for i, (k, *_) in enumerate(spec, 3):
        if (
            k in ["tolerance", "lower", "follow", "drop", "limit", "higher"]
            and cfg[0][k] != source[k]
        ):
            print(k, cfg[0][k], "->", source[k])
            patch["Rules!B" + str(i)] = [[source[k]]]
    if args.command == "compare":
        print("PAPER version", other[2])
        return
    if args.command == "promote":
        check(args.version == other[2], "CONFIG version")
    check(sh.read() == cfg, "CONFIG concurrent edit")
    j.settings(cfg)
    if patch:
        sh.write(patch)
    j.settings(sh.read())


if __name__ == "__main__":
    main()
