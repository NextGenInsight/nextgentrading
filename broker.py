"""Dedicated IBKR USD stock account. Never guess which account to use."""

import math
import time
from datetime import datetime, timedelta
from decimal import Decimal as D

from ib_async import IB, MarketOrder, Stock

from engine import check
from journal import ET, day, now


class Broker:
    def __init__(self, env, account, port, client, armed):
        check(
            account and account.startswith("DU" if env == "PAPER" else "U"),
            "ACCOUNT type",
        )
        self.ib = ib = IB()
        ib.RequestTimeout = 15
        ib.RaiseRequestErrors = True
        self.account = account
        self.armed = armed
        ib.connect(
            "127.0.0.1", port, clientId=client, readonly=not armed, raiseSyncErrors=True
        )
        check(ib.managedAccounts() == [account], "ACCOUNT mismatch")
        ib.reqMarketDataType(1)
        self.cache = {}

    def close(self):
        self.ib.disconnect()

    def reconcile(self, j):
        ib = self.ib
        check(ib.isConnected() and ib.managedAccounts() == [self.account], "ACCOUNT")
        check(abs(ib.reqCurrentTime().timestamp() - time.time()) < 4, "DATA clock")
        pending = ib.reqAllOpenOrders()
        ib.reqExecutions()
        ib.sleep(0.3)
        for f in sorted(ib.fills(), key=lambda x: x.execution.time):
            e = f.execution
            fee = f.commissionReport
            check(
                e.acctNumber == self.account
                and e.side in ("BOT", "SLD")
                and fee.execId == e.execId
                and fee.currency == "USD"
                and 0 <= fee.commission < 10000
                and e.shares == int(e.shares),
                "RECONCILE commissions",
            )
            j.record(
                e.orderRef,
                e.execId,
                f.contract.symbol,
                "BUY" if e.side == "BOT" else "SELL",
                int(e.shares),
                D(str(e.price)),
                D(str(fee.commission)),
                e.time.astimezone(ET).strftime("%Y-%m-%d %H:%M:%S"),
                f.contract.conId,
            )
        actual = {}
        for p in ib.reqPositions():
            if not p.position:
                continue
            s = p.contract.symbol
            check(
                p.account == self.account
                and p.contract.secType == "STK"
                and p.contract.currency == "USD"
                and p.position > 0
                and s not in actual
                and j.all("select distinct cid from orders where s=?", s)
                == [(p.contract.conId,)],
                "RECONCILE positions",
            )
            actual[s] = p.position
        held = {s: j.book(s)["qty"] for (s,) in j.all("select distinct s from fills")}
        check(actual == {k: n for k, n in held.items() if n}, "RECONCILE mismatch")
        check(
            not pending and not j.all("select ref from orders where state!='Filled'"),
            "PENDING order",
        )
        values = {
            r.tag: D(r.value)
            for r in ib.accountValues(self.account)
            if r.currency == "USD"
            and r.tag
            in ("NetLiquidation", "TotalCashValue", "AvailableFunds", "SettledCash")
        }
        check(
            all(
                k in values and values[k].is_finite()
                for k in ("NetLiquidation", "TotalCashValue", "AvailableFunds")
            ),
            "ACCOUNT USD",
        )
        return values["NetLiquidation"], min(
            v for k, v in values.items() if k != "NetLiquidation"
        )

    def subscribe(self, s, j):
        if s in self.cache:
            return self.cache[s]
        ib = self.ib
        details = ib.reqContractDetails(Stock(s, "SMART", "USD"))
        check(len(details) == 1, "DATA contract")
        d = details[0]
        con = d.contract
        check(
            con.symbol == s
            and con.secType == "STK"
            and d.stockType == "COMMON"
            and con.primaryExchange in ("NYSE", "NASDAQ", "AMEX", "ARCA", "BATS")
            and d.timeZoneId in ("US/Eastern", "America/New_York", "EST5EDT"),
            "DATA stock",
        )
        check(
            not j.all("select ref from orders where s=? and cid!=?", s, con.conId),
            "RECONCILE contract",
        )
        session = next(
            (
                x
                for x in d.liquidHours.split(";")
                if x.startswith(day().replace("-", "") + ":")
            ),
            None,
        )
        check(session, "DATA session")
        bounds = (
            []
            if session.endswith("CLOSED")
            else [
                datetime.strptime(t, "%Y%m%d:%H%M").replace(tzinfo=ET)
                for t in session.split("-")
            ]
        )
        check(len(bounds) in (0, 2), "DATA hours")
        ticker = ib.reqMktData(con)
        ticks = {}

        def changed(t):
            for x in t.ticks:
                if x.tickType in (1, 2):
                    ticks[x.tickType] = time.monotonic()

        ticker.updateEvent += changed
        self.cache[s] = con, ticker, ticks, bounds
        return self.cache[s]

    def closing_price(self, s):
        con, _, _, bounds = self.cache[s]
        if not bounds or now() < bounds[1] + timedelta(minutes=1):
            return None
        if not hasattr(self, "closes"):
            self.closes = {}
        if s not in self.closes:
            bars = self.ib.reqHistoricalData(
                con, "", "1 D", "5 mins", "TRADES", True, formatDate=2, timeout=12
            )
            if (
                bars
                and bars[-1].date.astimezone(ET) + timedelta(minutes=5) == bounds[1]
                and bars[-1].close > 0
            ):
                self.closes[s] = D(str(bars[-1].close))
        return self.closes.get(s)

    def quotes(self, s):
        con, t, ticks, bounds = self.cache[s]
        check(
            bounds
            and bounds[0] <= now() < bounds[1]
            and t.marketDataType == 1
            and min(ticks.get(i, 0) for i in [1, 2]) >= time.monotonic() - 5
            and 0 < t.bid <= t.ask
            and math.isfinite(t.ask),
            "DATA stale",
        )
        return D(str(t.bid)), D(str(t.ask))

    def bars(self, s):
        con, t, ticks, bounds = self.cache[s]
        a, z = bounds
        end = now().replace(second=0, microsecond=0)
        end -= timedelta(minutes=end.minute % 5)
        check(a + timedelta(minutes=20) <= end < z, "DATA bar time")
        raw = self.ib.reqHistoricalData(
            con, "", "1 D", "5 mins", "TRADES", True, formatDate=2, timeout=12
        )
        values = {
            b.date.astimezone(ET): tuple(D(str(v)) for v in (b.high, b.low, b.close))
            for b in raw
        }
        bars = [values.get(end - timedelta(minutes=n)) for n in (20, 15, 10, 5)]
        check(all(b and 0 < b[1] <= b[2] <= b[0] for b in bars), "DATA bars")
        return bars, end

    def send(self, s, n, side, ref):
        check(self.armed, "ACCOUNT read only")
        order = MarketOrder(
            side, n, account=self.account, orderRef=ref, tif="DAY", outsideRth=False
        )
        trade = self.ib.placeOrder(self.cache[s][0], order)
        self.ib.sleep(1)
        return trade.order.permId
