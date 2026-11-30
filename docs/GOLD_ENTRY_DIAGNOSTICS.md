# Unified Gold entry rejection on November 30, 2026

## Recorded incident

The SQLite paper event ledger contains the 15:05 IST London reversal short for `NCCOGOLD2USD-USDT`. The next event is an entry rejection with the detail “The target leaves no positive reward after modeled trading costs.” The database was opened read-only. No service log files were present in its application-data directory. The persisted events are the source of truth for this calculation.

Gold was enabled, the app was in Paper mode, emergency stop was clear, and the Gold checkpoint continued advancing. The checkpoint recorded Legacy execution, a 1,000 USDT wallet, 1× leverage, a 25% margin cap, 0.25% trade risk, 1.25 minimum net reward-to-risk, 5 bps fee, 2 bps slippage, and 2 bps full spread. There was no Gold entry in the inspected ledger. The Legacy model uses the signal price and simulated costs, so the incident has no bid or ask measurement.

In `binocular/paper.py`, `GoldPaper.step()` rejected the setup because modeled reward after costs was negative. The short direction was the numeric value −1. Both original price levels were correctly placed for the direction.

| Input or result | USDT per Gold unit |
|---|---:|
| Signal and intended entry | 3,663.55000 |
| Stop | 3,666.05679 |
| Target | 3,659.73400 |
| Gross risk | 2.50679 |
| Gross reward | 3.81600 |
| Modeled short entry | 3,662.45094 |
| Modeled target cover | 3,660.83192 |
| Modeled stop cover | 3,667.15660 |
| Entry fee | 1.83123 |
| Target exit fee | 1.83042 |
| Round-trip spread at target | 0.73233 |
| Round-trip slippage at target | 1.46466 |
| Total estimated target costs | 5.85863 |
| Net risk | 8.37047 |
| Net reward | −2.04263 |

Gross reward-to-risk was 1.52227. Net was −0.24403. With fees alone the target still produces a small positive reward of 0.15436 USDT per unit, but falls below 1.25 net R. The full-cost rejection was correct. The defect was a generic message that conflated geometry and net economics.

## Fees and units

A direct public BingX contract probe returned maker 0.0002 (0.02%), taker 0.0005 (0.05%), size 0.0001, four decimal places for quantity, two for price, minimum quantity 0.0006 and minimum notional 2 USDT. The public funding quote reported a four-hour interval. The fee model converts 5 bps to 0.0005 and applies it to entry and exit notional, each at its own modeled execution price. Paper charges its configured rate on both legs, including modeled limits. There is no assumed maker rebate or guaranteed maker execution. [BingX market metadata reference](https://raw.githubusercontent.com/BingX-API/api-ai-skills/main/skills/swap-market/api-reference.md)

BingX documents order quantity in contract coin units. Paper quantity is expressed in Gold base units, so price × quantity gives USDT notional. The listed contract size is not applied a second time to a quantity already expressed in base units. Margin affects admission and size, while notional drives fees. Spread and slippage are included via the execution prices and recorded separately for attribution. They are not deducted from P&L again. Entry fees debit the wallet on entry and exit fees on exit. Funding records are applied at the actual funding timestamps for held positions. Future funding for an unfilled signal is unavailable and is excluded from these estimates. [BingX trade quantity reference](https://raw.githubusercontent.com/BingX-API/api-ai-skills/main/skills/swap-trade/api-reference.md)

## Fix and verification

The Gold ledger now records direction-specific geometry codes, separate nonpositive reward and below-minimum net R codes, and execution, quote, sizing, margin and portfolio risk codes. Linked confirmation and decision events expose prices, fee and cost components, quote data when observed, and gross and net reward-to-risk. **Gold Engine → Session and paper events** and the existing replay inspector show these fields. Older ledger rows keep their original messages and recorded amounts.

The test suite verifies both directions, the exact reported short, zero costs, fee-only and full costs, different fill prices, invalid stops and targets, and positive versus negative net reward. Enabled Gold worker coverage verifies the checkpoint-to-position path. An additional ledger test confirms approved orders are committed, positions survive reload, stop and target close positions, wallet balance changes, duplicates are suppressed, and confirmation and entry events produce distinct notification types. No real Telegram or macOS notification was sent. No strategy target, stop, cost setting or Binocular behavior was changed. The running user database was left intact and live trading remains disabled.

## Cost-aware research

Replayed 10,080 actual BingX one-minute candles and 42 funding records from November 23 through November 30, 2026 UTC, end exclusive. All runs kept the existing 1.25 minimum net reward-to-risk and recorded cost assumptions. For the wider reversal experiment, only the target changed from POC to the opposite edge of the same frozen value area. The original stop and confirmation rules were unchanged. The experiment was not added to runtime.

| Setup | Legacy closed / net USDT | Market closed / net USDT | Limit closed / net USDT |
|---|---:|---:|---:|
| Breakout, existing structural target | 6 / +8.35 | 6 / +8.35 | 4 / −0.04 |
| Reversal, existing POC target | 0 / 0.00 | 0 / 0.00 | 0 / 0.00 |
| Reversal, opposite value-area edge | 0 / 0.00 | 0 / 0.00 | 0 / 0.00 |

The 14 reversal confirmations were distributed across Sydney (2), Tokyo (4), London (5) and New York (3). Legacy POC replay produced six nonpositive net rewards, three geometrically invalid targets after modeled fills, and five positive rewards that fell below 1.25 net R. The wider target reduced nonpositive results to two, while the other twelve still failed the minimum. Legacy breakout closed two Sydney, one Tokyo, one London and two New York trades. Tokyo was the only losing session in that small sample. Those counts do not establish a session volatility or reversal expectancy effect. The experiment gives no reason to change production stops, targets, cost assumptions or minimum reward-to-risk. Quote-level historical execution and a sustained paper comparison were outside this verification.
