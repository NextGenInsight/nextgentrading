"""Pure policy. All timestamps are ET, monetary inputs are Decimal."""

import json
import re
from fractions import Fraction
from math import ceil
from decimal import Decimal as D
from hashlib import sha256

from layout import rows, spec


def check(ok, why):
    if not ok:
        raise ValueError(why)


def version(obj):
    return sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[
        :16
    ]


def validate(env, m, r):
    base = rows(env)
    check(
        m[:2] == base["Master"][:2]
        and r[:2] == base["Rules"][:2]
        and len(r) == len(spec) + 2
        and len(m) <= 22,
        "CONFIG layout",
    )
    cfg = {}
    for row, (k, default, lo, hi, label, _) in zip(r[2:], spec):
        check(len(row) == 4 and row[3] == k and row[0] == label, "CONFIG " + k)
        v = row[1]
        if type(default) == str:
            check(v in ("Y", "N"), "CONFIG " + k)
        else:
            check(type(v) in (int, float) and lo <= v <= hi, "CONFIG " + k)
            if k in ("orders", "limit", "days"):
                check(int(v) == v, "CONFIG integer " + k)
            v = D(str(v))
        cfg[k] = v
    stocks = {}
    for line in m[2:]:
        if not any(x != "" for x in line):
            continue
        check(len(line) == 7, "CONFIG row")
        on, s, b, q, t, mx, strategy = line
        check(
            on in ("Y", "N")
            and type(s) == str
            and re.fullmatch("[A-Z]{1,6}", s)
            and s not in stocks
            and strategy == "Rebound",
            "CONFIG ticker",
        )
        if mx == "" and on == "N":
            mx = 0
        check(
            all(type(x) == int and 0 < x <= 100000 for x in [b, q])
            and type(mx) == int
            and 0 <= mx <= 100000
            and (on == "N" or mx >= b),
            "CONFIG quantity",
        )
        check(
            type(t) in (float, int)
            and 0 < t <= 1000000
            and D(str(t)) * 100 == int(D(str(t)) * 100),
            "CONFIG target",
        )
        stocks[s] = (on, b, q, D(str(t)), mx)
    cfg["exitBasis"] = "Minimum shares / average USD"
    return cfg, stocks, version([cfg, stocks])


def book(fills, day):
    lots = []
    # Track average cost separately, leaving FIFO accounting and reports intact.
    sale_profits = {}
    entries = {}
    held = 0
    average = Fraction(0)
    streak = {}
    sales = {}
    last = ""
    low = None
    result = []
    for f in fills:
        ts, s, side, n, price, fee, eid, ref, ver, wave = f
        p, fee = D(price), D(fee)
        check(n > 0 and p > 0 and fee >= 0, "RECONCILE fill")
        net = D(0)
        if side == "BUY":
            average = (average * held + Fraction(p) * n + Fraction(fee)) / (held + n)
            a, amount = entries.get(ref, (0, D(0)))
            entries[ref] = (a+n, amount+p*n)
            last_buy = Fraction(entries[ref][1]) / entries[ref][0]
            held += n
            lots.append([n, p + fee / n])
            low = D(wave)
            if ts[:10] == day:
                a, b = streak.get(ref, (0, 0))
                streak[ref] = (a + n, b + p * n)
        else:
            check(side == "SELL", "RECONCILE side")
            average_net = (Fraction(p) - average) * n - Fraction(fee)
            held -= n
            streak.clear()
            last = ref
            a, b = sales.get(ref, (0, 0))
            sales[ref] = (a + n, b + p * n)
            net = n * p - fee
            while n:
                check(lots, "RECONCILE short")
                take = min(n, lots[0][0])
                net -= take * lots[0][1]
                lots[0][0] -= take
                n -= take
                if not lots[0][0]:
                    lots.pop(0)
            sale_profits[eid] = (D(average_net.numerator) / average_net.denominator, net)
        result.append([*f[:4], p, fee, net, eid, ref, ver])

    def avg(x):
        return x[1] / x[0]

    return dict(
        last_buy=last_buy if held else None,
        aged=False,
        qty=sum(n for n, p in lots),
        cost=sum((n * p for n, p in lots), D(0)),
        lots=lots,
        average=average if held else None,
        low=low,
        streak=len(streak),
        avg=avg(list(streak.values())[-1]) if streak else None,
        last=avg(sales[last]) if last else None,
        sale_profits=sale_profits,
        records=result,
        ts=fills[-1][0] if fills else "",
    )


def basis(b, n):
    total = D(0)
    for size, p in b["lots"]:
        take = min(n, size)
        total += take * p
        n -= take
    check(not n, "RECONCILE basis")
    return total


def entry_ceiling(b):
    # G persists across sessions and partial sales. Compare before rounding.
    return b["last_buy"] * Fraction(98, 100) if b["qty"] else None


def aged_exit(b, cap, fee, bid):
    # D requires at least $1 net on both average cost and FIFO, per order.
    required = Fraction(fee) + 1
    fifo = Fraction(0)
    threshold = None
    chosen = None
    qty = 0
    for count, price in b["lots"]:
        for _ in range(min(count, cap - qty)):
            qty += 1
            fifo += Fraction(price)
            cost = max(fifo, b["average"] * qty)
            needed = (cost + required) / qty
            threshold = needed if threshold is None else min(threshold, needed)
            if chosen is None and (Fraction(bid) >= needed or qty == cap):
                net = Fraction(bid) * qty - cost - Fraction(fee)
                chosen = (qty if net >= 1 else 0, D(net.numerator) / net.denominator)
            if qty == cap:
                return (*chosen, D(ceil(threshold * 100)) / 100)
    raise ValueError("RECONCILE incomplete FIFO lots")


def higher_required(c, b):
    return not b.get("aged") and c["higher"] == "Y" and b["last"] is not None


def exit_plan(b, stock, fee, bid):
    """Minimum eligible shares, estimated net USD, first eligible cent bid."""
    cap = min(b["qty"], stock[2])
    if not cap:
        return 0, None, None
    if b.get("aged"):
        return aged_exit(b, cap, fee, bid)
    gain = Fraction(bid) - b["average"]
    required = Fraction(stock[3]) + Fraction(fee)
    threshold = D(ceil((b["average"] + required / cap) * 100)) / 100
    # Compare exact fractions, even for repeating per-share commissions.
    qty = ceil(required / gain) if gain * cap >= required else 0
    net = gain * (qty or cap) - Fraction(fee)
    return qty, D(net.numerator) / net.denominator, threshold


def decide(c, stock, b, bars, bid, ask, total, cash, loss, attempts, bar_end):
    on, buy, sell, target, mx = stock
    qty = b["qty"]
    lot, net, _ = exit_plan(b, stock, c["fee"], bid)
    if on != "Y":
        return "WAIT", "Disabled", net
    if b["ts"] >= bar_end:
        return "WAIT", "Wait for new bar", net
    if (
        lot
        and c["sell"] == "Y"
        and (not higher_required(c, b) or bid > b["last"])
    ):
        return "SELL", ("Aged net $1" if b.get("aged") else "Net target"), net
    if c["pause"] == "Y":
        return "WAIT", "Buying paused", net
    if b["streak"] >= c["limit"]:
        return "WAIT", "Buy streak limit", net
    a, h, j, d = bars
    if b["streak"]:
        if c["follow"] == "N" or d[2] > b["avg"] * (1 - c["drop"] / 100):
            return "WAIT", "Await drop", net
        reason = "Follow-up"
    else:
        if not (
            a[1] > h[1] > j[1] <= d[1]
            and d[2] > j[2]
            and d[2] >= j[0] * (1 - c["tolerance"] / 100)
        ):
            return "WAIT", "No rebound", net
        if qty and c["lower"] == "Y" and j[1] >= b["low"]:
            return "WAIT", "Prior low", net
        reason = "Rebound"
    if qty and Fraction(ask) > entry_ceiling(b):
        return "WAIT", "Await 2% below last buy", net
    estimate = (ask * buy + c["fee"]) * (1 + c["buffer"] / 100)
    for fail, why in [
        (loss >= c["loss"], "Daily loss"),
        (attempts >= c["orders"], "Daily entries"),
        (qty + buy > mx, "Max shares"),
        (estimate > cash, "Cash"),
        (total + estimate > c["cap"], "Purchase limit"),
        (b["cost"] + estimate > c["exposure"], "Symbol limit"),
    ]:
        if fail:
            return "WAIT", why, net
    return "BUY", reason, net


def permitted(initial, current, side, armed):
    c, _, v = current
    return (
        armed
        and initial == v
        and c["trade"] == "Y"
        and (
            (side == "BUY" and c["pause"] == "N")
            or (side == "SELL" and c["sell"] == "Y")
        )
    )


def scenarios(config):
    c, stocks, v = config
    t = next(iter(stocks.values()), ("Y", 1, 1, D(1), 1))[3]
    stock = ("Y", 1, 1, t, 10)
    b = book(
        [("2026-01-02 10:00:00", "ABC", "BUY", 1, "100", "0", "e", "r", v, "90")],
        "2026-01-02",
    )
    tests = []

    def run(name, expected, price, bid, **changes):
        params = dict(c, **changes)
        actual = decide(
            params,
            stock,
            b,
            [(100, 95, 98)] * 3 + [(price, price, price)],
            bid,
            price,
            D(100),
            D("1e8"),
            0,
            0,
            "2026-01-02 10:05:00",
        )[0]
        tests.append(
            [name, expected, actual, "PASS" if expected == actual else "FAIL", v]
        )

    edge = 100 - max(c["drop"], D(2))
    limits = dict(
        cap=D(10000),
        exposure=D(10000),
        orders=2,
        loss=10,
        pause="N",
        follow="Y",
        limit=2,
        fee=D(0),
    )
    run("Drop boundary", "BUY", edge, edge, **limits)
    run("Above threshold", "WAIT", edge + D(".001"), edge, **limits)
    run("Pause buying", "WAIT", edge, edge, **(limits | dict(pause="Y")))
    run("Position budget", "WAIT", edge, edge, **(limits | dict(cap=100)))
    run("Streak limit", "WAIT", edge, edge, **(limits | dict(limit=1)))
    run(
        "Net target",
        "SELL",
        100 + t + c["fee"],
        100 + t + c["fee"],
        sell="Y",
        pause="Y",
    )
    run(
        "Below target",
        "WAIT",
        100 + t + c["fee"],
        100 + t + c["fee"] - D(".01"),
        sell="Y",
        pause="Y",
    )
    return tests
