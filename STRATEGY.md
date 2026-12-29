# Rebound v2 · behavior and boundaries

## Decision sequence

1. Read Master and Rules together. Require matching environment labels and schema, numeric literals, explicit Y/N switches and unique uppercase symbols. A version identifies the normalized settings, including the symbol list. Change History records observed versions, not every keystroke.
2. Check local time against the broker, account binding, contract identity, positions, reported fees and unresolved orders. Only a single matching DU paper or U live account, USD stocks, whole shares and USD commissions are supported. A mismatch blocks the cycle.
3. During regular liquid hours, use four completed five-minute TRADES bars and real-time bid/ask updates within five seconds. The loop checks in the first minute following a five-minute boundary. Missing data can skip a bar. A symbol and boundary produce one durable decision ID. After one submission the engine returns for reconciliation. It never replays missed signals.
4. Test exits first. Choose the smallest whole share count whose gain at the bid over weighted average cost (including entry fees) covers the estimated sale fee and Master target. Respect Sell Cap, shares held and the optional higher sale rule. Recheck quantity before submission. Realized reports use FIFO, so individual sales may differ from the average-cost estimate. Holdings remain overnight. There is no stop loss.
5. For initial entry, lows A > B > C and D ≥ C, close D > close C and close D ≥ high C × (1 − tolerance / 100). With holdings, the lower-low switch compares C to the last entry wave. After a buy, wait for a bar ending after the execution. Additional entries use the most recent buy order's weighted price × (1 − drop / 100). A sale or new ET day resets the streak. Split fills count as one order.
6. Apply max shares, buy attempts, equity loss, cash and cost limits. Estimated new cost equals (ask × shares + fee) × (1 + buffer / 100). Daily loss uses the larger loss from the previous observed session’s last equity (first reading on initial setup) and broker daily P&L, floored at zero. Missing broker P&L blocks entries. It blocks entries only. Deposits, withdrawals and late starts affect this measurement. No cash-flow adjustment is applied.
7. Immediately before transmission, reconcile again, re-read configuration and require the same version, matching permission, spreads up to 0.1% and a fresh decision. Reserve a unique intent on disk before sending a regular-session limit order at the original ask for buys (DAY) or bid for sells (GTD until the next regular session closes). Reserve outstanding buy costs, skip symbols with working orders and verify broker details on reconnect. The database and broker are separate systems. Never assume that a missing response means no execution.

## Additional entry and aged position rules

- G applies to every buy while shares remain. The buy limit must be at most 98% of the last buy order's quantity-weighted fill price. The existing follow-up close test still applies during a streak. Neither midnight nor a partial sale resets G.
- D starts on the second regular trading day after the last fill, including a partial fill. Confirm an intervening session from recorded decisions or broker daily bars. Without confirmation use the normal exit rule. D replaces the Master target and higher-price condition. Choose the smallest allowed quantity yielding at least USD 1 after entry fees and the configured estimated exit fee under both weighted average and FIFO. Partial execution and actual fees can change realized profit.

## Reports

Portfolio marks use bid while open. After the close the engine looks for the final regular-session bar. PENDING can display the last available mark. A checked bar is not a broker statement. Daily uses one row per traded or held symbol per observed date. Performance summarizes today, week, month, year and all observed history, then attributes realized amounts to symbol and exit version. Fees include buys and sells. Win rate groups sales by order. Drawdown samples first and latest observed daily equity. It can miss intraday extremes.

The journal is the source of historical records. Worksheet views show at most 998 recent rows per log. Decision Log also applies the chosen calendar-day window. System Log covers up to 30 days. Use export for the full local tables. Version comparisons are descriptive and not controlled backtests.

## Release checklist

- Run tests after installation. Check the version and the six-parameter diff before promotion.
- Observe signals independently in PAPER. Test reboots, stale quotes, disconnects, a rejected order, partial fills and session close against the actual broker before live use.
- Use one writer per account. Do not mix with manual trades or other strategies. The process does not import historical holdings, recover missing prior-session fills automatically, adjust for splits or reconcile canceled orders automatically.
- Treat a blocked or stale dashboard as a request to check the broker. Keep original statements and a private backup. Local execution, account access, permissions and cloud connectivity are operator responsibilities.
