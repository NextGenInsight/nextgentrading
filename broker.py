"""Dedicated IBKR USD stock account. Never guess which account to use."""

import math
import time
from datetime import datetime, timedelta
from decimal import Decimal as D

from ib_async import IB, ExecutionFilter, LimitOrder, Stock

from engine import check
import safety
import order_life
from journal import ET, day, now


class Broker:
    def __init__(self, env, account, port, client, armed):
        check(
            account and account.startswith("DU" if env == "PAPER" else "U"),
            "ACCOUNT type",
        )
        if armed:
            safety.require_host_ack()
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
        self.hours = {}
        self.env = env
        self.pending = None
        self.pnl = ib.reqPnL(account)
        self.daily_pnl = None

    def authorize(self, cfg, side, s):
        limits = safety.authorize(cfg, self.env, side, s)
        if side == "BUY":
            check(
                self.daily_pnl.is_finite() and abs(self.daily_pnl) < D("1e15"),
                "ACCOUNT daily PnL unavailable",
            )
        check(not safety.stop_path(self.env).exists(), "LOCAL STOP")
        return limits

    def close(self):
        self.ib.disconnect()

    def watch_errors(self, j):
        if getattr(self, "_watching", False):
            return
        last = j.error_times

        def on_error(req_id, code, text, *_):
            # Order errors only. IB also routes farm status and data notices here.
            if (
                code
                not in {
                    103,
                    105,
                    107,
                    109,
                    110,
                    111,
                    113,
                    135,
                    161,
                    201,
                    202,
                    203,
                    321,
                    387,
                    388,
                    399,
                    10147,
                    10148,
                    10268,
                }
                or req_id < 0
            ):
                return
            if code in {321, 399} and not any(
                t.order.orderId == req_id for t in self.ib.trades()
            ):
                return
            at = time.monotonic()
            if at - last.get(code, -1e10) < 60:
                return
            j.log("IB ERROR " + str(code), str(text)[:160])
            last[code] = at
            safety.alert(self.env, str(code))

        # ib_async merges updates into a cached Trade and can retain the sent
        # tif and goodTillDate. Observe the decoded reply before that merge.
        original = self.ib.wrapper.openOrder

        def observe_order(orderId, contract, order, orderState):
            try:
                if order.tif == "GTD" or j.all(
                    "select 1 from limits_log where ref=? and tif='GTD'", order.orderRef
                ):
                    j.raw(
                        "GTD OPEN",
                        order.orderRef,
                        dict(tif=order.tif, goodTillDate=order.goodTillDate),
                    )
            finally:
                original(orderId, contract, order, orderState)

        self.ib.wrapper.openOrder = observe_order
        self.ib.errorEvent += on_error
        self._watching = True

    def execution_history(self):
        # ib_async keeps the FIRST event for an execId in fills(), including
        # its original timestamp. Only reqExecutions confirms execution time.
        ib = self.ib
        history = getattr(self, "_confirmed", {})
        for attempt in range(2):
            request = ExecutionFilter(acctCode=self.account)
            if not history or attempt:
                request.time = (now() - timedelta(days=6)).strftime("%Y%m%d-00:00:00")
            queried = ib.reqExecutions(request)
            ib.sleep(0.3)
            cached = {f.execution.execId: f for f in ib.fills()}
            # Keep confirmed prior sessions when the default query rolls over.
            history = {key: f for key, f in history.items() if key in cached}
            for f in queried:
                e = f.execution
                check(
                    e.time.utcoffset() is not None, "RECONCILE missing execution zone"
                )
                history[e.execId] = f
            if cached.keys() <= history.keys():
                self._confirmed = history
                return history, cached
            # A fill can arrive while a history request is in flight.
        raise ValueError("PENDING execution history")

    def reconcile(self, j):
        self.watch_errors(j)
        ib = self.ib
        check(ib.isConnected() and ib.managedAccounts() == [self.account], "ACCOUNT")
        check(abs(ib.reqCurrentTime().timestamp() - time.time()) < 4, "DATA clock")
        self.pending = None
        checked_at = now()
        pending = ib.reqAllOpenOrders()
        self.pending = len(pending)
        executions, cached = self.execution_history()
        for f in sorted(executions.values(), key=lambda x: x.execution.time):
            e = f.execution
            check(e.acctNumber == self.account, "ACCOUNT execution mismatch")
            symbol = f.contract.symbol
            order = j.all("select s,side,cid,ts from orders where ref=?", e.orderRef)
            if not order or order[0][:3] != (
                symbol,
                {"BOT": "BUY", "SLD": "SELL"}.get(e.side),
                f.contract.conId,
            ):
                safety.isolate(j, self.env, symbol, "unknown fill")
                if order:
                    safety.isolate(
                        j, self.env, order[0][0], "execution identity mismatch"
                    )
                continue
            # Commission reports are attached to the cached fill, often
            # leaving the separate historical response with a blank report.
            source = cached.get(e.execId, f)
            if source is not f:
                other = source.execution
                if (
                    source.contract.conId != f.contract.conId
                    or source.contract.symbol != symbol
                    or any(
                        getattr(other, key) != getattr(e, key)
                        for key in (
                            "acctNumber",
                            "orderRef",
                            "permId",
                            "side",
                            "shares",
                            "price",
                        )
                    )
                ):
                    safety.isolate(j, self.env, symbol, "execution data mismatch")
                    continue
            fee = source.commissionReport
            if fee.execId != e.execId:
                fee = f.commissionReport
            check(
                fee.execId == e.execId
                and fee.currency == "USD"
                and 0 <= fee.commission < 10000
                and e.shares == int(e.shares),
                "RECONCILE commissions",
            )
            executed = e.time.astimezone(ET).strftime("%Y-%m-%d %H:%M:%S")
            submitted = order[0][3]
            if executed < submitted:
                safety.isolate(j, self.env, symbol, "execution before submission")
                continue
            try:
                j.record(
                    e.orderRef,
                    e.execId,
                    f.contract.symbol,
                    "BUY" if e.side == "BOT" else "SELL",
                    int(e.shares),
                    D(str(e.price)),
                    D(str(fee.commission)),
                    executed,
                    f.contract.conId,
                )
            except ValueError as exc:
                if str(exc) not in (
                    "RECONCILE overfill",
                    "RECONCILE changed execution",
                    "RECONCILE unknown fill",
                ):
                    raise
                safety.isolate(j, self.env, symbol, str(exc))
        actual = {}
        for p in ib.reqPositions():
            check(p.account == self.account, "ACCOUNT position mismatch")
            if not p.position:
                continue
            s = p.contract.symbol
            if not (
                p.contract.secType == "STK"
                and p.contract.currency == "USD"
                and p.position > 0
                and s not in actual
                and j.all("select distinct cid from orders where s=?", s)
                == [(p.contract.conId,)]
            ):
                safety.isolate(j, self.env, s, "position identity mismatch")
            actual[s] = p.position
        held = {s: j.book(s)["qty"] for (s,) in j.all("select distinct s from fills")}
        for s in actual.keys() | held.keys():
            if actual.get(s, 0) != held.get(s, 0):
                safety.isolate(j, self.env, s, "position quantity mismatch")
        data = ib.accountValues(self.account)
        if any(
            v.account == self.account
            and v.tag == "NetLiquidation"
            and v.currency == "EUR"
            for v in data
        ):
            for v in data:
                if (
                    v.account == self.account
                    and v.tag.removeprefix("$LEDGER-") == "ExchangeRate"
                    and v.currency == "USD"
                ):
                    j.raw("FX", v.tag, dict(currency=v.currency, value=v.value))
        eq, cash, fx = safety.balances(
            data,
            self.account,
            simulated=self.env == "PAPER" and self.account.startswith("DU"),
        )
        check(ib.isConnected(), "ACCOUNT disconnected")
        safety.resolve(
            j,
            ib,
            self.account,
            pending,
            self.env,
            list(executions.values()),
            checked_at,
        )
        self.daily_pnl = D(str(self.pnl.dailyPnL)) / fx
        return eq, cash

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
        self.hours[s] = d.liquidHours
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

    def send(self, s, n, side, ref, price, j, expiry):
        check(self.armed, "ACCOUNT read only")
        check(
            self.ib.isConnected() and self.ib.managedAccounts() == [self.account],
            "ACCOUNT mismatch",
        )
        check(
            price.is_finite() and price > 0 and side in ("BUY", "SELL") and n > 0,
            "DATA limit",
        )
        bounds = self.cache[s][3]
        check(bounds and bounds[0] <= now() < bounds[1], "DATA outside regular session")
        check(
            expiry
            == (
                ""
                if side == "BUY"
                else order_life.next_close(self.hours[s], now().date())
            ),
            "DATA order expiry",
        )
        order = LimitOrder(
            side,
            n,
            float(price),
            account=self.account,
            orderRef=ref,
            tif="DAY" if side == "BUY" else "GTD",
            goodTillDate=expiry,
            outsideRth=False,
        )
        self.pending = None
        trade = self.ib.placeOrder(self.cache[s][0], order)
        trade.statusEvent += lambda t: safety.evidence(j, t)
        self.ib.sleep(1)
        safety.evidence(j, trade)
        return trade.order.permId
