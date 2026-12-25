"""Regular-session limit orders. IBKR holds the expiry even while the runner is offline."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from zoneinfo import ZoneInfo
from engine import check
from journal import ET


def next_close(hours, today):
    # Require explicit coverage of each weekday. Never silently add another session.
    entries = hours.split(";")
    for offset in range(1, 11):
        d = today + timedelta(days=offset)
        if d.weekday() >= 5:
            continue
        key = d.strftime("%Y%m%d")
        rows = [r for r in entries if r.startswith(key + ":")]
        if rows == [key + ":CLOSED"]:
            continue
        session = [r for r in rows if r.startswith(key + ":0930-" + key + ":")]
        check(len(session) == 1, "DATA next regular session unknown")
        end = session[0].split("-")[1]
        check(end in (key + ":1600", key + ":1300"), "DATA next close unknown")
        dt = datetime.strptime(end, "%Y%m%d:%H%M").replace(tzinfo=ET)
        return dt.astimezone(timezone.utc).strftime("%Y%m%d-%H:%M:%S")
    raise ValueError("DATA next close missing")


def same_deadline(raw, expected):
    if not raw or not expected:
        return False
    if raw == expected:
        return True
    try:
        date, clock, zone = raw.split()
        actual = datetime.strptime(date + clock, "%Y%m%d%H:%M:%S").replace(
            tzinfo=ZoneInfo(zone)
        )
        return actual.astimezone(timezone.utc).strftime("%Y%m%d-%H:%M:%S") == expected
    except (ValueError, KeyError):
        return False


def active_orders(j, rows, pending, account, mismatch):
    local = {r[0]: r for r in rows}
    seen = set()
    symbols = set()
    for trade in pending:
        o = trade.order
        ref = o.orderRef
        check(
            ref in local and ref not in seen and o.account == account,
            "PENDING unknown broker order",
        )
        _, s, side, n, cid, perm = local[ref]
        details = j.all(
            "select price,tif,expiry from limits_log left join order_expiry using(ref) where ref=?",
            ref,
        )
        check(
            len(details) == 1 and s not in symbols,
            "RECONCILE duplicate or missing intent",
        )
        price, tif, expiry = details[0]
        check(
            trade.contract.conId == cid
            and trade.contract.symbol == s
            and o.action == side
            and o.orderType == "LMT"
            and D(str(o.lmtPrice)) == D(price)
            and not o.outsideRth
            and o.totalQuantity == n
            and o.permId > 0
            and (not perm or perm == o.permId)
            and o.tif == tif
            and (
                (side == "BUY" and tif == "DAY")
                or (
                    side == "SELL"
                    and tif == "GTD"
                    and same_deadline(o.goodTillDate, expiry)
                )
            )
            and trade.orderStatus.status
            in ("Submitted", "PreSubmitted", "PendingCancel"),
            "RECONCILE changed broker order",
        )
        count = j.all("select coalesce(sum(n),0) from fills where ref=?", ref)[0][0]
        reported = getattr(trade.orderStatus, "filled", None)
        if (
            s in j.quarantine
            or not 0 <= count < n
            or (reported is not None and reported != count)
            or (side == "SELL" and j.book(s)["qty"] < n - count)
        ):
            mismatch(s)
            seen.add(ref)
            symbols.add(s)
            continue
        j.put(
            "update orders set state=?,perm=? where ref=?",
            "Partial" if count else "Working",
            o.permId,
            ref,
        )
        seen.add(ref)
        symbols.add(s)
    return [r for r in rows if r[0] not in seen]


def reserved(j, c):
    total = D(0)
    for (
        n,
        price,
        filled,
    ) in j.all("""select o.n,l.price,coalesce((select sum(f.n) from fills f where f.ref=o.ref),0)
                 from orders o join limits_log l using(ref)
                 where o.side='BUY' and o.state in ('Working','Partial')"""):
        total += ((n - filled) * D(price) + c["fee"]) * (1 + c["buffer"] / 100)
    return total
