"""One process per account, explicitly armed on the command line."""

import argparse
import csv
import fcntl
import json
import os
import time
from decimal import Decimal as D
from pathlib import Path

import safety
import order_life
from broker import Broker
from engine import entry_ceiling, higher_required, exit_plan, check, decide, permitted, scenarios, version
from journal import Journal, day, now, stamp
from layout import spec
from sheets import Sheets, LiveControls


def apply_age(j, api, symbol, b):
    """Today is the second session or later if a session intervened."""
    today = day()
    last = b["ts"][:10]
    b["aged"] = False
    if not b["qty"] or not last or last >= today:
        return
    if j.all("select 1 from decisions where s=? and bar>=? and bar<? limit 1",
             symbol, last + " 23:59:59", today):
        b["aged"] = True
        return
    # Cover downtime with actual RTH dates. A missing history keeps normal exits.
    cache = api.__dict__.setdefault("_session_dates", {})
    key = (symbol, today)
    if key not in cache:
        try:
            bars = api.ib.reqHistoricalData(
                api.cache[symbol][0], "", "10 D", "1 day", "TRADES", True,
                formatDate=2, timeout=10
            )
            cache[key] = {bar.date.isoformat()[:10] for bar in bars}
        except (TimeoutError, ConnectionError):
            j.log("SKIP", f"{symbol} session history unavailable, normal target")
            return
    b["aged"] = any(last < date < today for date in cache[key])


def submit(j, api, sh, config, s, n, side, ref, low, quote, end):
    c, stocks, v = config
    equity, cash = api.reconcile(j)
    if s in j.quarantine or (side == "BUY" and j.quarantine):
        j.log("SKIP", f"{s} {side} quarantine")
        return False
    loss = safety.baseline(j, equity, api.daily_pnl)
    check(
        side != "BUY"
        or (
            loss < c["loss"]
            and cash >= (quote[1] * n + c["fee"]) * (1 + c["buffer"] / 100)
        ),
        "ACCOUNT limits",
    )
    current = sh.read()
    check(permitted(v, current, side, api.armed), "CONFIG changed before send")
    check(
        0 <= (now() - end).total_seconds() < 60,
        "DATA signal expired",
    )
    limits = api.authorize(config, side, s)
    try:
        price = safety.prices(
            quote, api.quotes(s), side, limits=limits, journal=j, symbol=s
        )
    except safety.QuoteDrop:
        return False
    check(
        not j.all("select ref from orders where s=? and " + safety.OPEN, s),
        "PENDING same symbol",
    )
    if side == "BUY":
        ceiling = entry_ceiling(j.book(s))
        if ceiling is not None and price > ceiling:
            j.log("SKIP", f"{s} above 2% entry ceiling")
            return False
        reserve = order_life.reserved(j, c)
        held = sum(
            j.book(sym)["cost"] for (sym,) in j.all("select distinct s from fills")
        )
        estimate = (price * n + c["fee"]) * (1 + c["buffer"] / 100)
        check(
            estimate + reserve <= cash and held + reserve + estimate <= c["cap"],
            "ACCOUNT reserved buys",
        )
    else:
        book = j.book(s)
        apply_age(j, api, s, book)
        minimum, _, _ = exit_plan(book, stocks[s], c["fee"], price)
        if not minimum or minimum != n or (
            higher_required(c, book) and price <= book["last"]
        ):
            j.log("SKIP", f"{s} exit conditions changed")
            return False
    tif = "DAY" if side == "BUY" else "GTD"
    expiry = "" if side == "BUY" else order_life.next_close(api.hours[s], now().date())
    # A durable reservation before transmission prevents replay on timeout/restart.
    with j.db:
        j.db.execute(
            "insert into orders values(?,?,?,?,?,?,?,?,?,?)",
            (
                stamp(),
                s,
                side,
                n,
                "Unconfirmed",
                ref,
                None,
                v,
                str(low),
                api.cache[s][0].conId,
            ),
        )
        j.db.execute("insert into limits_log values(?,?,?)", (ref, str(price), tif))
        j.db.execute("insert into order_expiry values(?,?)", (ref, expiry))
    perm = api.send(s, n, side, ref, price, j, expiry)
    j.put("update orders set perm=? where ref=?", perm, ref)
    j.log("ORDER", f"{ref} {side} LMT {price} {tif} {expiry}")
    return True


def local_data_error(api, exc):
    return api.ib.isConnected() and (
        isinstance(exc, ValueError)
        and str(exc).startswith("DATA ")
        or isinstance(exc, TimeoutError)
        or getattr(exc, "code", None) in (162, 200, 354, 10167, 10168)
    )


def cycle(j, api, sh, config):
    c, stocks, v = config
    j.settings(config)
    check(all(x[3] == "PASS" for x in scenarios(config)), "CONFIG tests")
    j.quarantine.clear()
    eq, cash = api.reconcile(j)
    loss = safety.baseline(j, eq, api.daily_pnl)
    attempts = j.all(
        "select count(*) from orders where side='BUY' and substr(ts,1,10)=?", day()
    )[0][0]
    symbols = set(stocks) | {
        s for (s,) in j.all("select distinct s from fills") if j.book(s)["qty"]
    }
    books = {s: j.book(s) for s in sorted(symbols)}
    waiting = {
        sym: side
        for sym, side in j.all("select s,side from orders where " + safety.OPEN)
    }
    reserve = order_life.reserved(j, c)
    total = sum(x["cost"] for x in books.values()) + reserve
    active = [s for s, b in books.items() if b["qty"] or stocks.get(s, ["N"])[0] == "Y"]
    failed = {}
    for s in active:
        if s in j.quarantine:
            continue
        try:
            api.subscribe(s, j)
        except Exception as exc:
            if not local_data_error(api, exc):
                raise
            failed[s] = exc
    api.ib.sleep(1)
    mode = "ARMED" if api.armed and c["trade"] == "Y" else "MONITOR"
    buying = (
        "Paused"
        if c["pause"] == "Y"
        else "Blocked"
        if mode != "ARMED"
        or j.quarantine
        or not active
        or loss >= c["loss"]
        or attempts >= c["orders"]
        or not c["exposure"]
        else "Enabled"
    )
    status = "IDLE"
    feed = "—"
    portfolio = []
    for s, b in sorted(books.items(), key=lambda item: not item[1]["qty"]):
        n = b["qty"]
        cost = b["cost"]
        stock = stocks.get(s, ("N", 1, 1, 0, 0))
        if s in j.quarantine:
            portfolio.append(
                [s, n, cost, "", "", None, "", "", b["streak"], "Quarantined"]
            )
            continue
        if s not in active:
            portfolio.append([s, 0, 0, None, 0, 0, None, None, 0, "Disabled"])
            continue
        submitting = False
        try:
            if s in failed:
                raise failed[s]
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
            apply_age(j, api, s, b)
            bid, ask = api.quotes(s)
            _, _, target = exit_plan(b, stock, c["fee"], bid)
            ceiling = entry_ceiling(b)
            drop = D(ceiling * 100 // 1) / 100 if ceiling is not None else None
            reason = "Pending " + waiting[s] if s in waiting else "Await next bar"
            if s not in waiting and (
                (now() - bounds[0]).total_seconds() >= 1200
                and now().minute % 5 == 0
                and now().second >= 3
            ):
                bars, end = api.bars(s)
                key = end.strftime("%Y-%m-%d %H:%M:%S")
                ref = "NG" + version([sh.env, s, key])
                if not j.all("select ref from decisions where ref=?", ref):
                    bid, ask = api.quotes(s)
                    q, _, target = exit_plan(b, stock, c["fee"], bid)
                    side, reason, net = decide(
                        c,
                        stock,
                        b,
                        bars,
                        bid,
                        ask,
                        total,
                        cash - reserve,
                        loss,
                        attempts,
                        key,
                    )
                    if side == "BUY" and j.quarantine:
                        side, reason = "WAIT", "Quarantine"
                    action = (
                        side if mode == "ARMED" or side == "WAIT" else "SIM " + side
                    )
                    j.put(
                        "insert into decisions values(?,?,?,?,?,?,?,?,?,?,?)",
                        stamp(),
                        s,
                        bars[-1][2],
                        bid,
                        n,
                        action,
                        f"{reason} × {q} shares" if side == "SELL" else reason,
                        v,
                        ref,
                        net,
                        key,
                    )
                    if side != "WAIT" and mode == "ARMED":
                        submitting = True
                        sent = submit(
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
                        if sent:
                            sh.write(
                                {
                                    "Dashboard!B9": [["Checking"]],
                                    "Dashboard!B3:B6": [
                                        ["ORDER SENT"],
                                        [stamp()],
                                        [v],
                                        ["Await reconciliation"],
                                    ],
                                }
                            )
                            return
                        reason = "Submission skipped"
                        submitting = False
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
        except Exception as exc:
            if not local_data_error(api, exc) or (
                submitting
                and (
                    not isinstance(exc, ValueError)
                    or j.all("select ref from orders where ref=?", ref)
                )
            ):
                raise
            failed[s] = exc
            if s in api.cache and api.cache[s][1] is not None:
                api.ib.cancelMktData(api.cache[s][0])
            api.cache.pop(s, None)
            if hasattr(api, "snap"):
                api.snap.pop(s, None)
            j.log(
                "DATA",
                s + " " + str(exc)[:65]
                if isinstance(exc, ValueError)
                else s + " unavailable",
            )
            safety.alert(
                sh.env,
                "종목 시세 점검 "
                + s
                + " "
                + (str(exc) if isinstance(exc, ValueError) else type(exc).__name__),
            )
            portfolio.append(
                [s, n, cost, "", "", None, "", "", b["streak"], "Data unavailable"]
            )
    if failed:
        status = "DATA CHECK"
    if j.quarantine:
        status = "QUARANTINE"
    if status != "OPEN":
        buying = "Paused" if c["pause"] == "Y" else "Blocked"
    totals = dict(
        mode=mode,
        buy=buying,
        equity=eq,
        cash=cash,
        pending=api.pending if isinstance(api.pending, int) else "Unknown",
        status=status,
        data=feed,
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
            safety.fault(sh.env, e)
            j.log("BLOCKED", msg)
            print(stamp(), msg, flush=True)
            try:
                sh.write(
                    {
                        "Dashboard!B9": [
                            [
                                api.pending
                                if api and api.pending is not None
                                else "Unknown"
                            ]
                        ],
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
    if args.command == "run" and args.arm is not None:
        safety.require_host_ack()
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
                sh,
                Sheets("PAPER", key, os.environ["PAPER_SHEET"]),
                safety.stop_path(env),
            )
        return run(args, sh, j, account)
    if args.command == "export":
        for table in [
            "daily",
            "decisions",
            "orders",
            "quote_drops",
            "limits_log",
            "order_expiry",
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
