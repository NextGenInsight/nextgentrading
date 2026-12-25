# NextGen Trading Engine V2

Google Sheets controls for an IBKR US stock strategy. English labels with muted Korean translations. Separate PAPER and LIVE files, broker connections and SQLite journals. **Experimental. No live execution certification.** Start with offline tests and an empty dedicated paper account.

[한국어 설치 및 운영 안내](GUIDE.ko.md) · [Strategy and limits](STRATEGY.md)

## What runs where

Google Sheets is the control panel. A local Python process reads configuration, evaluates regular-session five-minute bars and writes reports. A sheet by itself cannot trade. No credentials, account IDs, position files, personal tickers or trade data are supplied. You own and administer your installations.

| File | Role |
|---|---|
| layout.py, template.py, sheets.py | Bilingual workbook factory, validation controls, Sheets client |
| engine.py | Rule parser, FIFO accounting, decisions and example tests |
| broker.py | Local TWS / Gateway adapter |
| main.py | Loop, order gate, configuration comparison and export |
| journal.py | Position reconciliation inputs, snapshots and reports |
| Menu.gs | Optional bound Apps Script for pause controls and navigation |

## Setup

1. Use macOS or Linux with Python 3.11–3.14 and timezone data. The local lock relies on POSIX. Install in a private environment.

```sh
git clone https://github.com/NextGenInsight/nextgentrading.git
cd nextgentrading
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
```

2. Enable Google Sheets API in your Google Cloud project. Use a dedicated service account and a private key file outside this checkout with owner-only permissions. Create two blank Google spreadsheets and grant that service account editor access only to these files. Every editor can affect trading. Never share a configured trading sheet publicly. For an existing V2 workbook skip init. Use the ID between /d/ and /edit in each URL.

```sh
export GOOGLE_APPLICATION_CREDENTIALS="$HOME/.config/nextgen/service-account.json"
export PAPER_SHEET='replace-with-paper-sheet-id'
export LIVE_SHEET='replace-with-live-sheet-id'
python main.py PAPER init
python main.py LIVE init
python main.py PAPER test
python main.py LIVE test
```

Init replaces a single empty tab with 14 tabs. Master Guide starts in column I of Master and Rules Guide starts in column F of Rules. Leave the spacer columns blank. Optional menu installation: paste Menu.gs into the bound Apps Script editor for each new workbook and reload. The menu cannot enable orders. Compare, promote, restore and export are terminal commands.

3. Use TWS or IB Gateway with socket access restricted to localhost. Confirm the configured port, API permissions, unique client ID, US equities permissions, USD account reporting and subscribed real-time API bid/ask data. See [IBKR data](https://www.interactivebrokers.com/docs/market-data/tws-data-vs-api-data). Start with API read-only enabled. Supply only your local account values.

```sh
export PAPER_ACCOUNT='replace-with-DU-account'
export IB_PORT='replace-with-paper-socket-port'
export IB_CLIENT=72
python main.py PAPER run --once
python main.py PAPER run
```

A normal run never transmits. Stop with Ctrl+C. Use one process and one host per account. Do not share an account with another engine, including a previous version. Use a fresh, flat account with no unrelated executions. Imported positions, foreign-currency commissions, outside trades and unresolved orders require manual reconciliation and can block the entire loop. Never discard an existing journal to clear a block.

4. In Master enter Enabled, Symbol, Buy Qty, Sell Qty, Net Target, Max Shares, Rebound. Use whole shares and literal values. Set risk limits in Rules B15:B17. Zero blocks buys. Keep B3=N while editing. For a simulated signal review set B4=N on PAPER, enable a symbol and use an unarmed run. Verify API timestamps and compare results to TWS.

5. Order transmission requires a separate explicit local startup flag matching the selected environment (`--arm ENABLE-PAPER` for paper, `--arm ENABLE-LIVE` for live), broker write access, matching account, B3=Y and all checks. LIVE additionally needs LIVE_ACCOUNT and its own IB_PORT. Do not arm until paper results, outages, fees and reconnection handling have been independently verified. An armed process can send market orders. Losses can exceed configured estimates.

## Stop, resume and recover

* **Rules B4 = Y** blocks new buys after refresh. B5 controls sells independently. B3=N disables both. No process restart for these edits. The loop sleeps up to 25 seconds between completed checks and re-reads both inputs before sending. Network and broker calls add latency. An edit after the last read can race with submission. A timeout does not prove an order failed.
* Check Dashboard B4 (ET time), B5 (validated version) and B6 (buying state). A stale dashboard is inconclusive. To stop urgently, stop the local process, inspect TWS and manage outstanding orders directly. Neither a pause nor a shutdown cancels orders or liquidates holdings.
* A pending, canceled, partial or ambiguous order may lock the installation. Preserve the journal and compare order references, executions and account positions with the broker. There is no automatic override. Reconcile manually before restart.
* Back up the entire private ~/.nextgentrading directory with the process stopped. Restore only to the same account, environment and sheet. CSV exports are private records, not a database restore.

## Controlled promotion

Stop the destination process and set LIVE B3=N. Supply LIVE_ACCOUNT and both sheet IDs. Review the diff and run paper tests first.

```sh
python main.py LIVE compare
python main.py LIVE promote --version PAPER_VERSION_FROM_COMPARE
python main.py LIVE test
python main.py LIVE export
python main.py LIVE restore --version PREVIOUS_LOCAL_VERSION
```

Only six strategy parameters move (rebound band, lower low, follow-up, drop, streak, higher sale). Accounts, trading switches, symbols, risk limits, fees and history stay local. Restore uses this same allowlist. Do not edit during promotion. Inspect results before restarting. No automatic release from PAPER to LIVE.

## LIVE monitoring and read-only checks

Set GOOGLE_APPLICATION_CREDENTIALS, LIVE_SHEET and PAPER_SHEET as described above. Keep the two workbook IDs distinct. The controller uses the same LIVE journal and process lock as main.py.

- Run `python live_control.py` to monitor sheet settings and refresh Dashboard without connecting to a broker. Changing B3 cannot grant order authority to this process.
- Run `python preflight.py` with LIVE_ACCOUNT and IB_PORT set to your intended TWS session. This separate read-only check compares the account, counts positions and open orders, and requests quotes for Master symbols. A quote check cannot verify order permissions. No orders are sent.
- For both armed LIVE entry points, PAPER B3 must be N. An unreadable PAPER configuration blocks submission. The engine rechecks both workbooks before sending. Creating an empty file at `~/.nextgentrading/LIVE/STOP` blocks new LIVE submissions at the next check. Neither mechanism cancels outstanding orders.
- After independent validation, the controller accepts the same explicit local `--arm ENABLE-LIVE` option as the main runner. Stop the monitor before changing modes. The armed controller can transmit real orders when LIVE B3 is Y. Keep LIVE B4 at Y to block purchases while allowing eligible sales if B5 is Y. The check is one-way. Keep PAPER disabled during live operation and verify both dashboards after transitions.

The public tools use your own credentials and local environment variables. They do not install startup services.
