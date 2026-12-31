"""Private Telegram execution and cancellation receipts, persisted atomically with each execution."""

import sqlite3
import subprocess
import threading
import time
from decimal import Decimal as D
from pathlib import Path

TRANSPORT = Path(__file__).resolve().with_name("telegram-transport")


def usd(value):
    integer, _, fraction = format(D(value), "f").partition(".")
    return integer + "." + fraction.rstrip("0").ljust(2, "0")


def cancellation(env, ts, symbol, side, ordered, filled, price, tif, state):
    action = {"BUY": "매수", "SELL": "매도"}[side]
    label = "만료 자동취소" if state == "Expired" else "미체결 잔량 취소"
    return (
        f"[{env}] {symbol} {action} {label} ({tif}) / 취소 {ordered - filled}주 / "
        f"주당 지정가 USD {usd(price)} / 주문 {ordered}주 중 체결 {filled}주 / "
        f"확인 {ts} ET"
    )


def signed_usd(value):
    rounded = D(value).quantize(D("0.01"), rounding="ROUND_HALF_UP")
    return f"{rounded:+.2f}" if rounded else "0.00"


def dollars(value, *, compact=False):
    amount = D(value).quantize(D("0.01"), rounding="ROUND_HALF_UP")
    if compact and amount == amount.to_integral_value():
        return f"{amount:,.0f}$"
    return f"{amount:,.2f}$"


def receipt(env, ts, symbol, side, n, price, cumulative, ordered, *, held=None, profits=None):
    action = {"BUY": "매수", "SELL": "매도"}[side]
    status = "전량체결" if cumulative == ordered else "부분체결"
    position = "보유 확인 필요"
    if held is not None:
        position = f"보유 총 {held:,}주 / {dollars(D(price) * held, compact=True)}"
    detail = ""
    if side == "SELL":
        if profits is None:
            detail = " / 원가 확인 필요"
        else:
            avg, fifo = map(signed_usd, profits)
            detail = f" / 순손익 {avg}$"
            if fifo != avg:
                detail = f" / 순손익 평단 {avg}$ · FIFO {fifo}$"
    return (
        f"[{env}] {symbol} {action} {status} / {n}주 / {dollars(price)} / "
        f"총 {dollars(D(price) * n)} (수수료 제외) / {position}{detail} / {ts} ET"
    )


def deliver(db, env, transport=TRANSPORT):
    row = db.execute(
        "select eid,message,attempts from fill_outbox where env=? and sent is null and retry<=? order by rowid limit 1",
        (env, time.time()),
    ).fetchone()
    if not row:
        return False
    eid, message, attempts = row
    try:
        result = subprocess.run(
            [str(transport)], input=message, capture_output=True, text=True, timeout=72
        )
        ok = result.returncode == 0 and result.stdout.strip() == "OK"
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    with db:
        if ok:
            db.execute("update fill_outbox set sent=? where eid=?", (time.time(), eid))
        else:
            db.execute(
                "update fill_outbox set attempts=attempts+1,retry=? where eid=?",
                (time.time() + min(900, 15 * 2 ** min(attempts, 6)), eid),
            )
            print(env, "Telegram fill delivery failed, retry scheduled", flush=True)
    return True


def start(path, env):
    # The runner holds its exclusive process lock. Never block reconciliation on SSH.
    wake = threading.Event()

    def worker():
        db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=10)
        while True:
            wake.clear()
            try:
                while deliver(db, env):
                    pass
            except sqlite3.Error:
                print(env, "Telegram queue unavailable", flush=True)
            wake.wait(15)

    threading.Thread(target=worker, daemon=True, name="fill-notifications").start()
    return wake
