"""One private closing summary per US trading date. Read-only access to trading journals."""

import fcntl
import os
import re
import sqlite3
import subprocess
from contextlib import closing
from datetime import datetime, date, timedelta
from decimal import Decimal as D
from pathlib import Path
from zoneinfo import ZoneInfo

from engine import book
from journal import ET
from layout import headers

ROOT = Path(__file__).resolve().parent
BASE = Path.home() / ".nextgentrading"
# NYSE regular sessions, https://www.nyse.com/trade/hours-calendars
# Reporting only. Broker liquid hours determine order expiry.
CLOSED = {
    2026: "0101 0119 0216 0403 0525 0619 0703 0907 1126 1225",
    2027: "0101 0118 0215 0326 0531 0618 0705 0906 1125 1224",
    2028: "0117 0221 0414 0529 0619 0704 0904 1123 1225",
}
EARLY = {"2026-11-27", "2026-12-24", "2027-11-26", "2028-07-03", "2028-11-24"}
DAY = timedelta(days=1)


def url(sid, env):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{20,100}", sid):
        raise ValueError("Invalid spreadsheet id")
    # Match the tab IDs assigned by Sheets.init for new workbooks.
    default_gid = 100 + list(headers).index("Portfolio")
    gid = os.environ.get(env + "_PORTFOLIO_GID", str(default_gid))
    if not re.fullmatch(r"[0-9]{1,10}", gid):
        raise ValueError("Invalid Portfolio tab id")
    return f"https://docs.google.com/spreadsheets/d/{sid}/edit#gid={gid}"


def section(db, day, env):
    positions = []
    trades = []
    marked = D(0)
    missing = False
    through = day + " 23:59:59"
    for (symbol,) in db.execute(
        "select distinct s from fills where ts<=? order by s", (through,)
    ):
        rows = db.execute(
            "select * from fills where s=? and ts<=? order by ts,rowid",
            (symbol, through),
        ).fetchall()
        data = book(rows, day)
        trades.extend(x for x in data["records"] if x[0][:10] == day)
        qty = data["qty"]
        if qty:
            positions.append(f"{symbol} {qty}주")
            row = db.execute(
                "select qty,pnl,status from daily where day=? and s=?", (day, symbol)
            ).fetchone()
            if (
                row
                and row[0] == qty
                and row[2] == "CLOSE CHECKED"
                and row[1] is not None
            ):
                marked += D(row[1])
            else:
                missing = True
    lines = [env]
    if trades:
        for side, label in (("BUY", "매수"), ("SELL", "매도")):
            groups = {}
            for trade in trades:
                if trade[2] == side:
                    groups.setdefault(trade[1], []).append(trade)
            for symbol, group in sorted(groups.items()):
                amount = sum(x[3] * x[4] for x in group)
                lines.append(
                    f"{symbol} / {label} {len(set(x[8] for x in group))}건 / {sum(x[3] for x in group)}주 / ${amount:,.2f}"
                )
        net = sum(x[6] for x in trades)
        fees = sum(x[5] for x in trades)
        lines.append(f"실현손익 ${net:+,.2f} / 당일 수수료 ${fees:,.2f}")
    else:
        lines.append("장부상 당일 체결 없음")
    lines.append("보유 " + (", ".join(positions) or "없음"))
    if positions:
        lines.append("평가손익 " + ("종가 미확인" if missing else f"${marked:+,.2f}"))
    if db.execute("select 1 from sqlite_master where name='order_expiry'").fetchone():
        for sym, qty, px, expiry in db.execute(
            """select o.s,o.n-coalesce((select sum(f.n) from fills f where f.ref=o.ref),0),l.price,e.expiry
             from orders o join limits_log l using(ref) join order_expiry e using(ref)
             where o.ts<=? and o.side='SELL' and o.state in ('Working','Partial') and l.tif='GTD'""",
            (through,),
        ):
            until = (
                datetime.strptime(expiry, "%Y%m%d-%H:%M:%S")
                .replace(tzinfo=ZoneInfo("UTC"))
                .astimezone(ET)
            )
            if until.date().isoformat() > day:
                lines.append(
                    f"매도 대기 {sym} {qty}주 / 지정가 ${px} / {until:%m-%d %H:%M} ET까지"
                )
    pending = db.execute(
        "select count(*) from orders where ts<=? and state not in ('Filled','Cancelled','ApiCancelled','Expired','Rejected','VerifiedClosed') and not (side='SELL' and state in ('Working','Partial') and ref in (select ref from limits_log where tif='GTD') and substr(ts,1,10)=?)",
        (through, day),
    ).fetchone()[0]
    if pending:
        lines.append(f"확인 필요 주문 {pending}건")
    if not db.execute("select 1 from equity where day=?", (day,)).fetchone():
        lines.append("당일 계좌 대조 미확인")
    return lines


def summary(day, ids, base=BASE):
    lines = [f"[CLOSE] {day} 미국장 마감 (ET)", "단위 USD / 실현손익은 수수료 반영"]
    for env in ("PAPER", "LIVE"):
        folder = base / env
        dbpath = folder / "journal.sqlite3"
        lines.append("")
        try:
            if dbpath.exists():
                with closing(
                    sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True)
                ) as db:
                    db.execute("begin")
                    lines += section(db, day, env)
            else:
                status = (folder / "status.txt").read_text()
                lines.append(
                    env
                    + (
                        " 실행 중지 / 거래 장부 없음"
                        if " OFF " in status
                        else " 거래 장부 미확인"
                    )
                )
        except (sqlite3.Error, OSError, ArithmeticError, ValueError, TypeError):
            lines.append(env + " 거래 장부 조회 실패")
        lines.append(env + " 구글 시트 / Portfolio")
        lines.append(url(ids[env], env))
    return "\n".join(lines)


def due(day):
    if day.year not in CLOSED:
        raise ValueError("Update the NYSE reporting calendar")
    if day.weekday() >= 5 or day.strftime("%m%d") in CLOSED[day.year].split():
        return None
    return datetime(
        day.year,
        day.month,
        day.day,
        13 if day.isoformat() in EARLY else 16,
        25,
        tzinfo=ET,
    )


def tick(now, cfg, state, send):
    state.execute("create table if not exists sent(day text primary key,at text)")
    first = max(date.fromisoformat(cfg["start"]), now.date() - 7 * DAY)
    while first <= now.date():
        when = due(first)
        key = first.isoformat()
        if (
            when
            and now >= when
            and not state.execute("select 1 from sent where day=?", (key,)).fetchone()
        ):
            msg = summary(key, cfg["sheets"])
            if not send(msg):
                raise RuntimeError("Closing report delivery failed")
            with state:
                state.execute("insert into sent values(?,?)", (key, now.isoformat()))
            print("Closing report delivered", key, flush=True)
        first += DAY


def deliver(msg):
    result = subprocess.run(
        [str(ROOT / "telegram-transport")],
        input=msg,
        text=True,
        capture_output=True,
        timeout=80,
    )
    return result.returncode == 0 and result.stdout.strip() == "OK"


if __name__ == "__main__":
    os.umask(0o077)
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    ids = {env: os.environ[env + "_SHEET"] for env in ("LIVE", "PAPER")}
    if ids["PAPER"] == ids["LIVE"]:
        raise ValueError("Use distinct spreadsheets")
    with (BASE / "report.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(sqlite3.connect(BASE / "delivery.sqlite3")) as state:
            now = datetime.now(ET)
            state.execute(
                "create table if not exists activation(id integer primary key, start text)"
            )
            with state:
                state.execute(
                    "insert or ignore into activation values(1,?)",
                    (now.date().isoformat(),),
                )
            start = state.execute("select start from activation where id=1").fetchone()[
                0
            ]
            tick(now, dict(start=start, sheets=ids), state, deliver)
