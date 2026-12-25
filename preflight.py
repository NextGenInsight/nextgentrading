"""One-off, read-only TWS check. Never places or modifies orders."""

from ib_async import IB, Stock
from sheets import Sheets
import os
from engine import check
from journal import now
from datetime import timedelta
import math


def main():
    symbols = Sheets(
        "LIVE", os.environ["GOOGLE_APPLICATION_CREDENTIALS"], os.environ["LIVE_SHEET"]
    ).read()[1]
    api = IB()
    try:
        api.RequestTimeout = 12
        api.connect(
            "127.0.0.1",
            int(os.environ["IB_PORT"]),
            clientId=int(os.getenv("IB_CHECK_CLIENT", "84")),
            readonly=True,
            timeout=5,
            raiseSyncErrors=True,
        )
        accounts = api.managedAccounts()
        check(
            accounts == [os.environ["LIVE_ACCOUNT"]] and accounts[0].startswith("U"),
            "Single live account required",
        )
        print("Live connection verified ••••" + accounts[0][-4:])
        print(
            "Positions:",
            len([p for p in api.reqPositions() if p.position]),
            "Open orders:",
            len(api.reqAllOpenOrders()),
        )
        api.reqMarketDataType(1)
        for symbol in symbols:
            details = api.reqContractDetails(Stock(symbol, "SMART", "USD"))
            check(len(details) == 1, "Ambiguous contract")
            t = api.reqMktData(details[0].contract)
            api.sleep(6)
            print(
                symbol,
                "quote received"
                if t.marketDataType == 1
                and 0 < t.bid <= t.ask
                and math.isfinite(t.ask)
                and t.time
                and timedelta(0) <= now() - t.time < timedelta(seconds=5)
                else "real-time quote unverified",
            )
            api.cancelMktData(details[0].contract)
    finally:
        api.disconnect()


if __name__ == "__main__":
    main()
