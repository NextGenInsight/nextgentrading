"""LIVE controller. Default startup has no order authority."""

import fcntl
import os
import re
import sys
import time
from pathlib import Path
import safety
from broker import Broker
from engine import check, scenarios
from journal import Journal, stamp, day
from sheets import Sheets, LiveControls
from main import cycle

ROOT = Path.home() / ".nextgentrading" / "LIVE"


def state(cfg, approved, paper_off):
    c, stocks, _ = cfg
    if c["trade"] != "Y":
        return "OFF / 실행 중지"
    if not approved:
        return "LOCKED / 승인 전"
    if not paper_off:
        return "PAPER ON / 모의 실행 중"
    if not any(x[0] == "Y" for x in stocks.values()):
        return "NO SYMBOL / 종목 미설정"
    if c["pause"] == "Y" and c["sell"] == "N":
        return "PAUSED / 매매 중지"
    if c["pause"] == "N" and any(c[k] <= 0 for k in ("orders", "loss", "exposure")):
        return "LIMITS / 한도 미설정"
    return "READY"


def display(sh, cfg, reason, connection):
    c, _, v = cfg
    sh.write(
        {
            "Dashboard!B3:B6": [
                [reason],
                [stamp()],
                [v],
                ["Paused / 매수 중지" if c["pause"] == "Y" else "Blocked / 차단"],
            ],
            "Dashboard!B9": [["Unknown"]],
            "Dashboard!B11": [[connection]],
        }
    )


def watch():
    if "--arm" in sys.argv[1:]:
        safety.require_host_ack()
    os.umask(0o077)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = (ROOT / "run.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    approved = sys.argv[1:] == ["--arm", "ENABLE-LIVE"]
    check(not sys.argv[1:] or approved, "Invalid mode")
    account = os.environ.get("LIVE_ACCOUNT", "")
    key = os.environ["GOOGLE_APPLICATION_CREDENTIALS"]
    live = Sheets("LIVE", key, os.environ["LIVE_SHEET"])
    sh = LiveControls(
        live, Sheets("PAPER", key, os.environ["PAPER_SHEET"]), safety.stop_path("LIVE")
    )
    j = api = None
    if not approved and (ROOT / "journal.sqlite3").is_file():
        import sqlite3
        import fill_notify

        path = ROOT / "journal.sqlite3"
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            if (
                fill_notify.TRANSPORT.is_file()
                and db.execute(
                    "select 1 from sqlite_master where type='table' and name='fill_outbox'"
                ).fetchone()
            ):
                fill_notify.start(path, "LIVE")
        finally:
            db.close()
    if approved:
        check(re.fullmatch("U[0-9]+", account), "Missing verified account")
        check(int(os.environ["IB_PORT"]) in range(1, 65536), "Invalid IB_PORT")
        j = Journal(
            ROOT / "journal.sqlite3", ["LIVE", os.environ["LIVE_SHEET"], account]
        )
    opened = previous = None
    while True:
        try:
            cfg = live.read()
            if cfg[2] != previous:
                tests = scenarios(cfg)
                check(all(x[3] == "PASS" for x in tests), "CONFIG tests")
                previous = cfg[2]
            permitted = False
            if approved and cfg[0]["trade"] == "Y":
                try:
                    sh.paper_off()
                    permitted = True
                except ValueError as ex:
                    if str(ex) != "PAPER ON":
                        raise
            reason = state(cfg, approved, permitted)
            if (safety.stop_path("LIVE")).exists():
                reason = "LOCAL STOP"
            if reason != "READY" and cfg[0]["trade"] == "Y":
                safety.alert("LIVE", "거래 차단 " + reason)
            if reason != "READY":
                if api:
                    api.close()
                    api = None
                display(sh, cfg, reason, "No connection / 미연결")
            else:
                if not api or opened != day():
                    if api:
                        api.close()
                    api = Broker(
                        "LIVE",
                        account,
                        int(os.environ["IB_PORT"]),
                        int(os.getenv("IB_CLIENT", "83")),
                        True,
                    )
                    opened = day()
                active = sh.read()
                check(active == cfg, "CONFIG changed")
                cycle(j, api, sh, active)
            (ROOT / "status.txt").write_text(stamp() + " " + reason + " " + cfg[2])
        except Exception as exc:
            safety.fault("LIVE", exc)
            pending = api.pending if api and api.pending is not None else "Unknown"
            if api:
                api.close()
                api = None
            (ROOT / "status.txt").write_text(stamp() + " BLOCKED " + type(exc).__name__)
            try:
                sh.write(
                    {
                        "Dashboard!B9": [[pending]],
                        "Dashboard!B3:B6": [
                            ["BLOCKED"],
                            [stamp()],
                            ["Check connection"],
                            ["Blocked"],
                        ],
                    }
                )
            except Exception:
                pass
        delay = min(25, 304 - time.time() % 300)
        if api:
            api.ib.sleep(delay)
        else:
            time.sleep(delay)


if __name__ == "__main__":
    watch()
