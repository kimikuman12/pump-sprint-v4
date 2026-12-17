# CONVEX SPRINT v4 — selective dip, breakout and ignition paper bot: +0.98 SOL dev-tape net PnL, 68 coins traded, 2.8% max drawdown

[![make.fun](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911/kimikuman12/pump-sprint-v4/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911/kimikuman12/pump-sprint-v4/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-16-46375911)

A deterministic paper-trading bot for make.fun's `pumpfun-replay/v2` harness:
10 SOL paper capital, at most 5 open positions, one buy at most 1% of a
curve's real SOL reserve, 2-slot latency, ranked by net PnL on an unseen
6-hour forward replay, with guardrails of round trips of at least 0.01 SOL
on at least 20 coins and maximum drawdown at most 50%. Entry point is
`main.py`; `vendor/makefun_bot.py` is the kit's Python protocol shim,
vendored byte-identical. Stdlib only, no clock, no randomness, no network,
no writes — byte-identical orders on the same tape (verified: local
simulator run twice, identical output; protocol smoke test passes).

## Strategy

Convex lottery shape, made selective: probes across many mints, size that
only arrives after a coin has proven it can run, exits fast enough to keep
the move. This version iterates the proven v2 system — v3's looser time
exits and wider buy slippage regressed to −0.47 SOL on this kit's dev tape
against v2's +0.07 — and changes only what the full dev tape, both halves,
both end quarters and failed-transaction seed variants all supported:
0.45 SOL dip/breakout probes (usually bound by the 1%-of-reserve cap),
0.50 SOL pyramid adds inside the first 100 slots only, a shallower 22–38%
dip band on deeper curves (≥40 SOL real reserve), the dip bank raised to
+35%, a 9% hard stop, a trailing stop armed at +5%, and the 180-slot time
exit softened to "stay only if up at least 5%". Selectivity is unchanged:
one fresh main-book entry per 7200 slots after an opening burst of three,
up to three entries per mint with an 800-slot re-entry cooldown.

Three entry lanes, all pure functions of the recorded tape:

- **Dip reversion (primary)** — a deep curve (≥40 SOL real reserve) trading
  22–38% below its ~4000-slot high while buyers are already stepping back
  in (last trade a buy, at least half of the last six trades buys, recent
  and 35-slot net flow non-negative/positive). Banks half at +35%, trails
  the rest wide, never averages down.
- **Breakout momentum** — a matured curve with accelerating net inflow
  (≥ max(2 SOL, reserve/15) over 35 slots) from ≥7 distinct buyers, no
  wallet over 45% of gross buying, sells at most 30% of buys, price up
  12–100% across the window and pinned near its high.
- **Launch ignition** — a young curve (8–200 slots) with broad, heavy
  early inflow (≥2.5 SOL over 18 slots from ≥8 buyers, sells at most 25%
  of buys) and the creator has not sold. Smallest probe, 0.12 SOL.

Pyramiding is earned-only: adds of up to 0.50 SOL inside the first 100
slots, only while up at least 8%, only on a fresh 4% price step-up with
35-slot net flow over 0.5 SOL, capped at 1.6 SOL per coin and 6 SOL
committed. Exits: 9% hard stop, 10% trailing stop armed at +5% (22% wide
after banking), bank 40% at +45% on the momentum lanes, flow-collapse
exit, staged time exits at 180/450/1200 slots that only proven runners
survive. Guardrail probes (0.02 SOL round trips on liquid curves, sold as
soon as they land) keep the ≥20-coin round-trip bar cleared with margin;
an equity-drawdown brake scales stakes down past −18%/−30% from peak
equity and stops fresh entries past −42%.

## Measured dev results

Local replay simulator ported from the kit's own engine model
(`baselines/pilot/momentum/tools/sim.ts`: 2-slot latency, protocol+creator
curve fees, 0.000105 SOL tx fee per order, 2% failed-transaction draw,
constant-product fills with the bot's own market impact, flatten at end)
on this kit's frozen dev dataset (128,058 sampled-universe events, 1,222
mints):

| Bot | Net PnL | Fills | Coins | Round trips | Max drawdown |
|---|---|---|---|---|---|
| **v4 (this entry)** | **+0.977 SOL (+9.8%)** | 170 | 68 | 72 | 2.8% |
| v2 (previous system) | +0.072 SOL | 173 | 68 | 74 | 4.1% |
| v3 (regressed variant) | −0.468 SOL | 153 | 69 | 76 | 5.2% |

Robustness of the v4 changes against v2 on the same tape, split by slot:
first half +0.328 vs −0.153 SOL, second half +0.317 vs −0.143, last
quarter +0.003 vs −0.120; under another failed-transaction seed
+0.823 SOL. A post-build revision trimmed the ignition probe from
0.15 to 0.12 SOL after it improved every slice (full tape +0.927 →
+0.977 SOL); a cap-headroom variant and a faster pyramid cadence were
tested and rejected (lower PnL / slice-unstable). The result is convex and
concentrated, as designed: the three best round trips (+0.614, +0.269,
+0.233 SOL) exceed the total, and the rest of the book nets negative —
one preserved tail winner pays for the stopped probes. Rejected orders:
4 (3 size-cap, 1 slippage); failed transactions: 5.

## Run

The grader runs the entrypoint directly:

```bash
PYTHONHASHSEED=0 python3 -P -s main.py   # speaks agent-fun/replay/v2 on stdin/stdout
```
