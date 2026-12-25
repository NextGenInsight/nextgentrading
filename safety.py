"""Order safeguards common to both runners. No network access on import."""

import json, re, subprocess, time, threading, sys
from pathlib import Path
from decimal import Decimal as D
from functools import lru_cache
from engine import check, version
from journal import day, stamp
import order_life
import fill_notify

HOME = Path(__file__).resolve().parent
LIMITS = ("orders", "cap", "exposure", "loss", "limit")
OPEN = "state not in ('Filled','Cancelled','ApiCancelled','Expired','Rejected','VerifiedClosed')"
MAX_SPREAD = D("0.001")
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


def policy(cfg, env):
    c, stocks, _ = cfg
    return dict(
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
            and D(t) >= D(old[2])
            and (side == "SELL" or (b <= old[0] and mx <= old[3])),
            "CONFIG symbol approval",
        )


def prices(quote, latest, side):
    for bid, ask in (quote, latest):
        check(0 < bid <= ask and (ask - bid) <= bid * MAX_SPREAD, "DATA spread")
    check(side in ("BUY", "SELL"), "CONFIG side")
    price = D(quote[1 if side == "BUY" else 0])
    check(
        price.is_finite() and price > 0 and D(str(float(price))) == price, "DATA price"
    )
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


def resolve(j, ib, account, pending, env):
    rows = j.all("select ref,s,side,n,cid,perm from orders where " + OPEN)
    rows = order_life.active_orders(j, rows, pending, account)
    if not rows:
        return
    completed = ib.reqCompletedOrders(apiOnly=True)
    for ref, s, side, n, cid, perm in rows:
        count = j.all("select coalesce(sum(n),0) from fills where ref=?", ref)[0][0]
        matches = [
            t
            for t in completed
            if t.order.orderRef == ref and t.order.account == account
        ]
        state = None
        local = j.all("select state,qty from evidence where ref=?", ref)
        if matches:
            check(len(matches) == 1, "RECONCILE ambiguous order")
            t = matches[0]
            o = t.order
            check(
                t.contract.conId == cid
                and o.action == side
                and (not perm or o.permId == perm)
                and o.filledQuantity == count,
                "RECONCILE final quantity",
            )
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
                check(qty == count, "RECONCILE missing fills")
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
