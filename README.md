# NextGen Trading Engine V2

**To run paper trading, you need an IBKR desktop app, Google Sheets and a computer running Python.** You edit settings and review results in Sheets. Python reads those settings and connects to the logged-in IBKR app on the same computer.

[한국어 설치 및 운영 안내](GUIDE.ko.md) · [Strategy and limits](STRATEGY.md)

## Before you install

| What you need | What to prepare |
|---|---|
| Computer | macOS or Linux, Python 3.11–3.14, Git and an internet connection. Keep the computer awake and the Python process running during trading. |
| Google account | Create two separate, private [Google Sheets](https://sheets.google.com/) files in your browser. Use one for PAPER and one for LIVE. You can close the browser after setup. |
| Google Cloud access | Enable the Google Sheets API and create a service account. This is the identity Python uses to read settings and write reports. |
| Interactive Brokers (IBKR) | Start with an empty IBKR paper trading account. Install **one** desktop application, [Trader Workstation (TWS)](https://www.interactivebrokers.com/en/trading/tws.php) or [IB Gateway](https://www.interactivebrokers.com/en/trading/ibgateway-latest.php?p=stable). Keep it logged in. The mobile app alone cannot provide this connection. |
| Market data | The public engine requires real-time US stock bid and ask data through the IBKR API, including for PAPER signals. Your account may need a paid subscription. [Check API data access](https://www.interactivebrokers.com/docs/market-data/tws-data-vs-api-data). |

**Try it in stages.** Step 1 runs offline tests without either account after installation. Step 2 creates and tests the spreadsheets without IBKR. Step 3 connects to PAPER without submitting orders. You can complete all three without logging into a live brokerage account.

This is experimental software. Start with PAPER and keep automated orders off. The repository includes no credentials, personal trading records or preconfigured accounts.

## Setup

### 1. Install Python dependencies and run the offline tests

Run the following in a terminal. If you already downloaded and extracted the ZIP, open its folder in the terminal and start at the `python3` line. Continue the setup in the same terminal so your environment variables stay available.

```sh
git clone https://github.com/NextGenInsight/nextgentrading.git
cd nextgentrading
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
```

Look for `OK` at the end of the test output. This checks the code locally.

### 2. Connect two Google spreadsheets

1. [Enable the Google Sheets API](https://developers.google.com/workspace/guides/enable-apis) in your Google Cloud project.
2. [Create a service account and a JSON key](https://developers.google.com/workspace/guides/create-credentials). Keep the key outside this checkout with owner-only permissions. Never paste it into a sheet or upload it to GitHub.
3. Create two blank Google spreadsheets named PAPER and LIVE. In each file select **Share**, enter the service account email and choose **Editor**. Keep general access restricted. Editors can change trading settings.
4. In each URL, copy the ID between `/d/` and `/edit`. Replace the two placeholders below and use your actual JSON file path. Skip both `init` commands if you already have V2 workbooks.

```sh
export GOOGLE_APPLICATION_CREDENTIALS="$HOME/.config/nextgen/service-account.json"
export PAPER_SHEET='replace-with-paper-sheet-id'
export LIVE_SHEET='replace-with-live-sheet-id'
python main.py PAPER init
python main.py LIVE init
python main.py PAPER test
python main.py LIVE test
```

Run `init` once per new file with a single blank tab. Verify that each file has 14 tabs and every result in Rule Test says `PASS`. Master Guide starts in column I of Master and Rules Guide starts in column F of Rules. Leave the spacer columns blank. For an optional menu, paste [Menu.gs](Menu.gs) into the bound Apps Script editor for each new workbook and reload. The menu cannot enable orders. Compare, promote, restore and export are terminal commands.

### 3. Connect to IBKR without sending orders

Log into **Paper Trading** in TWS or IB Gateway. In TWS open **Global Configuration → API → Settings**, enable socket clients, restrict access to localhost and keep **Read-Only API** enabled for this check. [IBKR API settings](https://www.interactivebrokers.com/docs/tws-api/doc/api-settings)

Replace the account and port below with the values from your paper session. TWS defaults to `7497` for PAPER. Check the actual socket port in your app, especially if using Gateway. [IBKR port guide](https://www.interactivebrokers.com/support/faq/content/api-connect-paper-trading-account-29950139)

Use a unique client ID and confirm US equities permissions, USD or EUR base reporting with USD funds and real-time API data access.

```sh
export PAPER_ACCOUNT='replace-with-DU-account'
export IB_PORT='replace-with-paper-socket-port'
export IB_CLIENT=72
python main.py PAPER run --once
```

Check PAPER Dashboard for `MONITOR` in B3 and an updated timestamp in B4. If you see `BLOCKED`, consult Troubleshooting. A blank Master does not test quotes. Verify them during market hours after adding a symbol.

Use `python main.py PAPER run` for continuous monitoring. Neither command sends orders. Stop with Ctrl+C. Use one process and one host per account. Do not share an account with another engine, including a previous version. Use a fresh, flat account with no unrelated executions. Account failures and unresolved order identities block all orders. Symbol discrepancies are isolated as described below. Never discard an existing journal to clear a block.

### 4. Review signals on PAPER

In Master enter Enabled, Symbol, Buy Qty, Sell Cap, Net Target, Max Shares, Rebound. For existing sheets rename Master D2 to `Sell Cap / 최대 매도량` with trading off. This caps each sale. The engine selects the fewest shares meeting the USD target using weighted average entry cost including fees. New LIVE limit approvals use the Master target, including decreases. Older LIVE approvals retain their target floor. Use whole shares and literal values. Set risk limits in Rules B15:B17. Zero blocks buys. Keep B3=N while editing. For a simulated signal review set B4=N on PAPER, enable a symbol and use an unarmed run. Verify API timestamps and compare results to TWS.

### 5. Understand order permissions

Order transmission requires a separate explicit local startup flag matching the selected environment (`--arm ENABLE-PAPER` for paper, `--arm ENABLE-LIVE` for live), broker write access, matching account, B3=Y and all checks. LIVE additionally needs LIVE_ACCOUNT and its own IB_PORT. Do not arm until paper results, outages, fees and reconnection handling have been independently verified. Review local limits with `python manage.py PAPER limits` and approve the displayed version with `python manage.py PAPER approve --version VERSION` before arming. Repeat separately for LIVE. Approval binds the installation to this machine and directory. Buy limits at the decision ask expire at the regular close (DAY). Sell limits at the decision bid expire at the following trading session’s close (GTD). Working orders remain active when paused. Telegram delivery requires a private telegram-transport executable in the installation directory. Losses can exceed configured estimates.

## Stop, resume and recover

* **Rules B4 = Y** blocks new buys after refresh. B5 controls sells independently. B3=N disables both. No process restart for these edits. The loop sleeps up to 25 seconds between completed checks and re-reads both inputs before sending. Network and broker calls add latency. An edit after the last read can race with submission. A timeout does not prove an order failed.
* Check Dashboard B4 (ET time), B5 (validated version) and B6 (buying state). A stale dashboard is inconclusive. To stop urgently, stop the local process, inspect TWS and manage outstanding orders directly. Neither a pause nor a shutdown cancels orders or liquidates holdings.
* Back up the entire private ~/.nextgentrading directory with the process stopped. Restore only to the same account, environment and sheet. CSV exports are private records, not a database restore.

Both armed entry points exit immediately unless the private `register-primary` helper is present or you explicitly set `ACK_SINGLE_HOST=YES`. Set it only after confirming that one machine controls the account. This acknowledgement does not coordinate machines or replace the arm flag or PAPER interlock. The only STOP file is `~/.nextgentrading/<ENV>/STOP`, where `<ENV>` is `PAPER` or `LIVE`. It blocks new submissions while present. It does not cancel existing orders.

| Evidence | Automatic handling | Operator action |
|---|---|---|
| Confirmed cancellation, expiry or rejection with matching fills | Close the remaining order and keep all fills. | None if the account reconciles. |
| Positive permId, at least five minutes since submission, no open or completed order and no executions or recorded fills | Mark Cancelled without sending a cancellation or replaying the signal. | Check the broker if its history is incomplete. |
| Inactive, absent from open orders for a submission at least five minutes old | Mark Rejected even without error 201. | Review the order error log. |
| Unconfirmed without permId, incomplete evidence, PendingSubmit or PreSubmitted | No inferred closure. A verified working order reserves its symbol. An ambiguous order blocks trading. | Check TWS and the journal. Never infer cancellation from a timeout alone. |
| Matching partial quantity | Keep Partial until completion or confirmed termination. | Do not resubmit the balance. |
| Unknown fill, position difference or partial quantity mismatch | Quarantine that symbol for both sides, alert, and suspend all new buys for this cycle. Other symbols can still sell. | Reconcile the discrepancy. Checks repeat each cycle. |
| Wrong account or unavailable account values | Block all submissions. | Restore the correct connection and verify balances. |

Stop the runner, back up its journal and inspect `python manage.py PAPER pending`. After verifying broker records use `python manage.py PAPER close --ref REF --filled N --confirm CONFIRM-CLOSED-REF`, substituting the exact reference twice. For LIVE replace PAPER with LIVE. Same-day closure requires zero fills, a positive permId, five minutes elapsed and a read-only check of open orders, completed API orders and executions. Set the environment's account, sheet ID and IB_PORT for the bound account. Any contrary evidence or failed query prevents closure. Prior sessions retain the statement quantity check and GTD expiry guard. Successful closure writes VerifiedClosed and an events audit record. The command never sends orders.

### Local execution checks

The top-level fields in `<ENV>.limits.json` default to `buy_spread=0.001`, `sell_spread=0.003` and `drift=0.003`. Existing approvals use these defaults for missing fields. Reapproval preserves custom values. The maximum of decision and latest (ask − bid) / bid is checked against the side's limit. Adverse drift is (latest ask − limit) / limit for buys and (limit − latest bid) / limit for sells. Only values above a threshold drop the signal. The limit price stays unchanged. Inspect QUOTE DROP events and the exported quote_drops counters by symbol, side and metric. GTD and FX events record broker values. Order error events retain the code and first 160 characters locally in the journal. The error notification contains only the code.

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

## Source files

| File | Role |
|---|---|
| layout.py, template.py, sheets.py | Bilingual workbook factory, validation controls, Sheets client |
| engine.py | Rule parser, FIFO accounting, decisions and example tests |
| broker.py | Local TWS / Gateway adapter |
| main.py | Loop, order gate, configuration comparison and export |
| journal.py | Position reconciliation inputs, snapshots and reports |
| Menu.gs | Optional bound Apps Script for pause controls and navigation |
| live_control.py, preflight.py | LIVE settings monitor and read-only account checks |

## Optional Telegram notifications

Supply a private executable named `telegram-transport` in the project directory. It receives one UTF-8 message on standard input. Return exit code zero and print `OK` only after successful delivery. Keep tokens, recipients and the executable outside version control. The engine queues execution and cancellation receipts in the local journal and retries failed sends. A lost acknowledgement can cause duplicate delivery. Without a transport the engine can still run, but Telegram messages will not be sent.

For single-line execution and cancellation receipts, allow the dollar sign, thousands separator and middle dot ('$', ',' and '·'). For example, the relay can validate these receipts with Python `re.fullmatch(r'\[(LIVE|PAPER|TEST)\] [A-Za-z0-9가-힣 ._:/()+$,·-]{1,250}', message)`. Use separate validation for multiline reports.

Closing reports group buys and sells by ticker and link to each Portfolio tab. For copied or imported sheets, set `PAPER_PORTFOLIO_GID` and `LIVE_PORTFOLIO_GID` to the numeric `gid` shown in each Portfolio URL. New workbooks created by the engine default to `101`. Allow the `#gid=` fragment in your private transport.

For a combined daily summary, schedule `python close_report.py` every five minutes with both sheet IDs in the environment. The job reads the local journals without connecting to IBKR. It becomes due 25 minutes after the regular close, includes links to both sheets, and retries up to seven days of missed reports after activation. The [NYSE reporting calendar](https://www.nyse.com/trade/hours-calendars) covers 2026–2028. Review it for unscheduled closures and update it before 2029.

Local approval checks the installation directory and the macOS platform UUID or Linux machine ID. An optional private `register-primary` executable can enforce a shared host registry at approval time. Without that integration, independent installations can approve themselves. Keep one writer per account.
