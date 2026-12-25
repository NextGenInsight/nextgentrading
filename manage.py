"""Evidence-based recovery and explicit, version-bound local limits. Never sends orders."""

import argparse, fcntl, json, os, sqlite3
from pathlib import Path
from engine import check, version
from ib_async import IB, ExecutionFilter
import tempfile, time
from journal import day, stamp
import safety
from datetime import datetime, timezone


def settings(env):
    if (safety.HOME / "paper.py").exists():
        check(env == "PAPER", "CONFIG environment")
        from paper import PaperSheet

        return PaperSheet().read()
    if (safety.HOME / "live_sheet.py").exists():
        check(env == "LIVE", "CONFIG environment")
        from live_sheet import LiveSheet

        return LiveSheet().read()
    from sheets import Sheets

    return Sheets(
        env, os.environ["GOOGLE_APPLICATION_CREDENTIALS"], os.environ[env + "_SHEET"]
    ).read()


def verify_absence(db, env, ref, perm):
    account = os.environ[env + "_ACCOUNT"]
    check(account.startswith("DU" if env == "PAPER" else "U"), "ACCOUNT type")
    identity = version([env, os.environ[env + "_SHEET"], account])
    check(
        db.execute("select identity from binding").fetchall() == [(identity,)],
        "ACCOUNT binding",
    )
    ib = IB()
    ib.RequestTimeout = 15
    ib.RaiseRequestErrors = True
    try:
        ib.connect(
            "127.0.0.1",
            int(os.environ["IB_PORT"]),
            clientId=int(os.getenv("IB_CLIENT", "72")),
            readonly=True,
            raiseSyncErrors=True,
        )
        check(ib.managedAccounts() == [account], "ACCOUNT mismatch")
        check(abs(ib.reqCurrentTime().timestamp() - time.time()) < 4, "DATA clock")
        opened = ib.reqAllOpenOrders()
        done = ib.reqCompletedOrders(apiOnly=True)
        fills = ib.reqExecutions(ExecutionFilter(acctCode=account))
        check(
            ib.isConnected()
            and safety.absent(ref, perm, opened, done, [*fills, *ib.fills()]),
            "PENDING broker evidence",
        )
    finally:
        ib.disconnect()


def recover(db, ref, qty, proof, *, env=None):
    with db:
        db.execute("begin immediate")
        row = db.execute(
            "select ts,n,state,perm from orders where ref=? and " + safety.OPEN, (ref,)
        ).fetchone()
        check(row and row[0][:10] <= day(), "RECONCILE unknown or future order")
        today = row[0][:10] == day()
        if (
            not today
            and db.execute(
                "select 1 from sqlite_master where name='order_expiry'"
            ).fetchone()
        ):
            expiry = db.execute(
                "select expiry from order_expiry where ref=?", (ref,)
            ).fetchone()
            if expiry and expiry[0]:
                check(
                    datetime.now(timezone.utc)
                    > datetime.strptime(expiry[0], "%Y%m%d-%H:%M:%S").replace(
                        tzinfo=timezone.utc
                    ),
                    "PENDING GTD not expired",
                )
        count = db.execute(
            "select coalesce(sum(n),0) from fills where ref=?", (ref,)
        ).fetchone()[0]
        check(
            count == qty and 0 <= qty < row[1],
            "RECONCILE statement does not match local fills",
        )
        check(
            proof == "CONFIRM-CLOSED-" + ref,
            "RECONCILE verify broker statement and closed status",
        )
        audit = f"{ref} confirmed qty {qty}"
        if today:
            check(
                env in ("PAPER", "LIVE")
                and row[3]
                and row[3] > 0
                and count == 0
                and safety.aged(row[0]),
                "PENDING same-day evidence required",
            )
            verify_absence(db, env, ref, row[3])
            audit += (
                f" same-day permId={row[3]} age>=300s open=0 completed=0 executions=0"
            )
        db.execute("update orders set state='VerifiedClosed' where ref=?", (ref,))
        db.execute(
            "insert into events values(?,?,?)",
            (stamp(), "MANUAL CLOSED", audit),
        )


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("env", choices=["PAPER", "LIVE"])
    parser.add_argument("action", choices=["limits", "approve", "pending", "close"])
    parser.add_argument("--version")
    parser.add_argument("--ref")
    parser.add_argument("--filled", type=int)
    parser.add_argument("--confirm")
    args = parser.parse_args()
    env = args.env
    if args.action in ("limits", "approve"):
        cfg = settings(env)
        obj = safety.policy(cfg, env)
        file = safety.HOME / (env + ".limits.json")
        if file.is_file():
            obj.update(
                {
                    k: str(v)
                    for k, v in safety.quote_limits(
                        json.loads(file.read_text())
                    ).items()
                }
            )
        print(cfg[2], json.dumps(obj, indent=2))
        if args.action == "approve":
            check(args.version == cfg[2], "CONFIG review limits and give exact version")
            safety.register(obj)
            with tempfile.NamedTemporaryFile(
                mode="w",
                dir=file.parent,
                prefix=file.stem + ".",
                suffix=".tmp",
                delete=False,
            ) as f:
                tmp = Path(f.name)
                json.dump(obj, f)
            tmp.replace(file)
        return
    root = safety.HOME
    lock = "controller.lock" if env == "LIVE" else "runner.lock"
    if not (root / "live_sheet.py").exists() and not (root / "paper.py").exists():
        root = Path.home() / ".nextgentrading" / env
        lock = "run.lock"
    else:
        check(
            (root / ("live_sheet.py" if env == "LIVE" else "paper.py")).exists(),
            "CONFIG environment",
        )
    path = root / "journal.sqlite3"
    check(path.is_file(), "CONFIG no journal")
    if args.action == "pending":
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        for row in db.execute(
            "select ts,s,side,n,state,ref,perm from orders where " + safety.OPEN
        ):
            print(row)
        return
    with (root / lock).open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)
        recover(db, args.ref, args.filled, args.confirm, env=env)
        print(
            "Closed after operator verification. Broker reconciliation remains mandatory."
        )


if __name__ == "__main__":
    main()
