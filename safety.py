"""Order safeguards common to both runners. No network access on import."""

import os
from datetime import datetime
import json, re, subprocess, time, threading, sys
from pathlib import Path
from decimal import Decimal as D
from functools import lru_cache
from engine import check, version
from journal import ET, day, stamp, now
import order_life
import fill_notify

HOME = Path(__file__).resolve().parent
LIMITS = ("orders", "cap", "exposure", "loss", "limit")
OPEN = "state not in ('Filled','Cancelled','ApiCancelled','Expired','Rejected','VerifiedClosed')"
QUOTE_DEFAULTS = dict(buy_spread="0.001", sell_spread="0.003", drift="0.003")
_last = {}
_lock = threading.Lock()


def alert(env, reason):
    # No account numbers, sheet content, IB error text or credentials in outbound messages.
    if env not in ("PAPER", "LIVE"):
        return
    reason = re.sub(r"[^a-zA-Z0-9가-힣 ._:/()+-]", " ", reason)[:160]
    key = (env, reason)
    with _lock:
        if time.monotonic() - _last.get(key, -1e10) < 900:
            return
        _last[key] = time.monotonic()

    def send():
        for delay in (0, 15, 60):
            time.sleep(delay)
            try:
                result = subprocess.run(
                    [str(HOME / "telegram-transport")],
                    input=f"[{env}] {stamp()} ET {reason}",
                    capture_output=True,
                    text=True,
                    timeout=72,
                )
                if result.returncode == 0 and result.stdout.strip() == "OK":
                    return
            except (OSError, subprocess.TimeoutExpired):
                pass
        print(stamp(), "Telegram delivery failed", env, flush=True)
        with _lock:
            _last.pop(key, None)

    threading.Thread(target=send, daemon=True).start()


def fault(env, exc):
    msg = str(exc)
    if not isinstance(exc, ValueError) or not msg.startswith(
        ("CONFIG ", "PENDING ", "RECONCILE ", "SYNC ", "DATA ", "ACCOUNT ", "LOCAL ")
    ):
        msg = type(exc).__name__
    alert(env, "자동매매 차단 / " + msg)


@lru_cache
def machine():
    if sys.platform.startswith("linux"):
        ident = Path("/etc/machine-id").read_text().strip()
        check(re.fullmatch("[a-f0-9]{32}", ident) and int(ident, 16), "CONFIG machine")
        return version([ident, str(HOME)])
    data = subprocess.check_output(
        ["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], text=True
    )
    found = re.findall(r'"IOPlatformUUID" = "([^"]+)"', data)
    check(len(found) == 1, "CONFIG machine")
    return version([found, str(HOME)])


def require_host_ack():
    if (
        not (HOME / "register-primary").is_file()
        and os.getenv("ACK_SINGLE_HOST") != "YES"
    ):
        raise SystemExit(
            "WARNING: register-primary missing. Confirm one writer per account with ACK_SINGLE_HOST=YES before arming."
        )


def stop_path(env):
    return Path.home() / ".nextgentrading" / env / "STOP"


def quote_limits(obj):
    values = {}
    for key, default in QUOTE_DEFAULTS.items():
        value = D(str(obj.get(key, default)))
        check(value.is_finite() and value >= 0, "CONFIG " + key)
        values[key] = value
    return values


def policy(cfg, env):
    c, stocks, _ = cfg
    return dict(
        **QUOTE_DEFAULTS,
        target_source="Master",
        host=machine(),
        env=env,
        limits={k: str(c[k]) for k in LIMITS},
        symbols={
            s: [b, q, str(t), mx]
            for s, (on, b, q, t, mx) in stocks.items()
            if on == "Y"
        },
        fee=str(c["fee"]),
        buffer=str(c["buffer"]),
    )


def register(obj):
    helper = HOME / "register-primary"
    if helper.exists():
        result = subprocess.run(
            [str(helper)],
            input=obj["env"] + " " + obj["host"],
            text=True,
            capture_output=True,
            timeout=15,
        )
        check(
            result.returncode == 0 and result.stdout.strip() == "OK",
            "CONFIG primary host unavailable or different",
        )


def authorize(cfg, env, side, symbol=None):
    path = HOME / (env + ".limits.json")
    check(path.is_file(), "CONFIG local approval required")
    approved = json.loads(path.read_text())
    current = policy(cfg, env)
    check(
        approved["host"] == current["host"] and approved["env"] == env, "CONFIG machine"
    )
    check(D(current["fee"]) >= D(approved["fee"]), "CONFIG fee")
    if side == "BUY":
        check(
            all(D(v) <= D(approved["limits"][k]) for k, v in current["limits"].items())
            and D(current["buffer"]) >= D(approved["buffer"]),
            "CONFIG local limits",
        )
    for s, (b, q, t, mx) in current["symbols"].items():
        if symbol is not None and symbol != s:
            continue
        old = approved["symbols"].get(s)
        check(
            old
            and q <= old[1]
            and (env == "PAPER" or approved.get("target_source") == "Master" or D(t) >= D(old[2]))
            and (side == "SELL" or (b <= old[0] and mx <= old[3])),
            "CONFIG symbol approval",
        )

    return quote_limits(approved)


class QuoteDrop(ValueError):
    pass


def prices(quote, latest, side, *, limits=None, journal=None, symbol=None):
    check(side in ("BUY", "SELL"), "CONFIG side")
    if limits is None:
        limits = quote_limits({})

    def guard(metric, value, limit):
        if value > limit:
            if journal is not None:
                journal.drop(symbol, side, metric, value, limit)
            raise QuoteDrop(f"{metric} {value:.8f} > {limit}")

    bid, ask = map(lambda x: D(str(x)), quote)
    current_bid, current_ask = map(lambda x: D(str(x)), latest)
    for b, a in ((bid, ask), (current_bid, current_ask)):
        check(b.is_finite() and a.is_finite() and 0 < b <= a, "DATA quote")
    price = ask if side == "BUY" else bid
    check(D(str(float(price))) == price, "DATA price")
    guard(
        "spread",
        max((ask - bid) / bid, (current_ask - current_bid) / current_bid),
        limits[side.lower() + "_spread"],
    )
    drift = (current_ask - price if side == "BUY" else price - current_bid) / price
    guard("drift", drift, limits["drift"])
    return price


def baseline(j, equity, pnl=None):
    prev = j.all("select last from equity where day<? order by day desc limit 1", day())
    start = D(prev[0][0]) if prev else equity
    j.put("insert or ignore into equity values(?,?,?)", day(), start, equity)
    j.put("update equity set last=? where day=?", equity, day())
    saved = D(j.all("select start from equity where day=?", day())[0][0])
    if isinstance(pnl, D) and pnl.is_finite() and abs(pnl) < D("1e15"):
        saved = max(saved, equity - pnl)
    return max(0, saved - equity)


def balances(data, account, *, simulated=False):
    def number(tag, currency):
        vals = {
            D(x.value)
            for x in data
            if x.tag.removeprefix("$LEDGER-") == tag
            and x.currency == currency
            and x.account == account
        }
        check(len(vals) == 1 and next(iter(vals)).is_finite(), "ACCOUNT " + tag)
        return vals.pop()

    base = {
        x.currency
        for x in data
        if x.tag == "NetLiquidation"
        and x.account == account
        and x.currency in ("USD", "EUR")
    }
    check(len(base) == 1, "ACCOUNT base currency")
    unit = base.pop()
    fx = D(1) if unit == "USD" else number("ExchangeRate", "USD")
    check(fx > 0, "ACCOUNT FX")
    funds = [number(k, unit) / fx for k in ("TotalCashValue", "AvailableFunds")]
    # Preserve the paper simulator's EUR buying-power model. Never borrow or
    # assume automatic conversion for LIVE.
    if simulated and unit == "EUR":
        return number("NetLiquidation", unit) / fx, min(funds), fx
    for tag in ("SettledCash", "CashBalance"):
        if any(
            x.account == account
            and x.tag.removeprefix("$LEDGER-") == tag
            and x.currency == "USD"
            for x in data
        ):
            funds.append(number(tag, "USD"))
    if unit == "EUR" and len(funds) == 2:
        funds.append(D(0))
    return number("NetLiquidation", unit) / fx, min(funds), fx


def aged(ts, checked_at=None):
    try:
        submitted = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=ET)
    except (ValueError, TypeError):
        return False
    return (checked_at or now()).timestamp() - submitted.timestamp() >= 300


def related(item, ref, perm):
    return item.orderRef == ref or bool(perm and getattr(item, "permId", None) == perm)


def absent(ref, perm, pending, completed, executions):
    return (
        bool(perm and perm > 0)
        and not any(related(t.order, ref, perm) for t in [*pending, *completed])
        and not any(related(f.execution, ref, perm) for f in executions)
    )


def isolate(j, env, s, reason):
    check(bool(s), "RECONCILE unknown symbol")
    if s not in j.quarantine:
        j.quarantine.add(s)
        j.log("QUARANTINE", f"{s} {reason}")
        alert(env, f"종목 격리 {s} / {reason}")


def log_gtd(j, trades):
    for t in trades:
        o = t.order
        if getattr(o, "tif", None) == "GTD" or j.all(
            "select 1 from limits_log where ref=? and tif='GTD'", o.orderRef
        ):
            j.raw("GTD", o.orderRef, dict(tif=o.tif, goodTillDate=o.goodTillDate))


def resolve(j, ib, account, pending, env, executions=None, checked_at=None):
    rows = j.all("select ref,s,side,n,cid,perm from orders where " + OPEN)
    log_gtd(j, pending)
    rows = order_life.active_orders(
        j,
        rows,
        pending,
        account,
        lambda sym: isolate(j, env, sym, "partial quantity mismatch"),
    )
    if not rows:
        return
    completed = ib.reqCompletedOrders(apiOnly=True)
    check(ib.isConnected(), "ACCOUNT disconnected")
    log_gtd(j, completed)
    for ref, s, side, n, cid, perm in rows:
        submitted, previous = j.all("select ts,state from orders where ref=?", ref)[0]
        check(
            previous != "Unconfirmed" or (perm and perm > 0), "PENDING unverified order"
        )
        if s in j.quarantine:
            continue
        count = j.all("select coalesce(sum(n),0) from fills where ref=?", ref)[0][0]
        matches = [t for t in completed if related(t.order, ref, perm)]
        state = None
        local = j.all("select state,qty from evidence where ref=?", ref)
        if matches:
            check(len(matches) == 1, "RECONCILE ambiguous order")
            t = matches[0]
            o = t.order
            check(
                o.account == account
                and o.orderRef == ref
                and t.contract.conId == cid
                and o.action == side
                and (not perm or o.permId == perm),
                "RECONCILE final quantity",
            )
            if o.filledQuantity != count:
                isolate(j, env, s, "completed quantity mismatch")
                continue
            state = t.orderStatus.status
            if local == [("Rejected", count)] and state in (
                "Inactive",
                "Cancelled",
                "ApiCancelled",
            ):
                state = "Rejected"
        else:
            if local:
                state, qty = local[0]
                if qty != count:
                    isolate(j, env, s, "execution quantity mismatch")
                    continue
            elif previous in ("Inactive", "PendingSubmit", "PreSubmitted"):
                state = previous
            elif count and count < n:
                # A partially filled order is never inferred to have expired.
                if executions is None:
                    executions = ib.reqExecutions()
                qty = sum(
                    f.execution.shares
                    for f in executions
                    if related(f.execution, ref, perm)
                )
                if qty != count:
                    isolate(j, env, s, "partial quantity mismatch")
                else:
                    j.put("update orders set state='Partial' where ref=?", ref)
                continue
            elif perm and aged(submitted, checked_at):
                if executions is None:
                    executions = ib.reqExecutions()
                check(ib.isConnected(), "ACCOUNT disconnected")
                if absent(ref, perm, pending, completed, executions):
                    state = "Cancelled"
        if state == "Inactive" and aged(submitted, checked_at):
            state = "Rejected"
        if state == "Partial" and 0 < count < n:
            j.put("update orders set state='Partial' where ref=?", ref)
            continue
        check(
            state in ("Cancelled", "ApiCancelled", "Expired", "Rejected"),
            "PENDING unverified order",
        )
        # Save the terminal state and its receipt together, including after reconnect.
        ts = stamp()
        notice = None
        if state != "Rejected" and count < n and j.notify_env:
            limit = j.all("select price,tif from limits_log where ref=?", ref)
            if limit:
                price, tif = limit[0]
                notice = fill_notify.cancellation(
                    j.notify_env, ts, s, side, n, count, price, tif, state
                )
        with j.db:
            j.db.execute("update orders set state=? where ref=?", (state, ref))
            j.db.execute("insert into events values(?,?,?)", (ts, state, ref))
            if notice:
                j.db.execute(
                    "insert or ignore into fill_outbox(eid,env,message) values(?,?,?)",
                    ("cancel:" + ref, j.notify_env, notice),
                )
        if notice and j.wake:
            j.wake.set()
        if state == "Rejected":
            alert(env, "주문 거부 " + s + " " + side)


def evidence(j, trade):
    o = trade.order
    st = trade.orderStatus
    codes = {item.errorCode for item in trade.log if item.errorCode}
    if 201 in codes:
        state = "Rejected"
    elif st.status == "Submitted":
        j.put(
            "delete from evidence where ref=? and state in ('Inactive','PreSubmitted','PendingSubmit')",
            o.orderRef,
        )
        return
    elif st.status in ("Inactive", "PreSubmitted", "PendingSubmit"):
        state = st.status
    elif st.status in ("Cancelled", "ApiCancelled", "Expired") and codes <= {202}:
        state = st.status
    else:
        return
    if st.filled >= 0 and int(st.filled) == st.filled:
        j.put(
            "insert or replace into evidence values(?,?,?)",
            o.orderRef,
            state,
            int(st.filled),
        )
