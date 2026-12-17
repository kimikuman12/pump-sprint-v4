"""CONVEX SPRINT v4 -- selective convex paper bot for pumpfun-replay/v2.

Ranked by net PnL on an unseen 6-hour forward replay (10 SOL paper, at most
five open positions, one buy at most 1% of a curve's real SOL reserve,
2-slot latency, guardrails: round trips of at least 0.01 SOL on at least
20 coins and maximum drawdown at most 50%).  The shape that ranks is
convex: probes across many mints, size that only arrives after a coin has
proven it can run, and exits fast enough to keep the move.  One preserved
tail winner pays for a book of stopped probes; safe small gains rank
nowhere.

This version iterates the v2 system (the proven one: v3's looser time
exits and wider buy slippage regressed on this kit's dev tape, -0.47 SOL
against v2's +0.07) and changes only what the dev tape plus its halves,
quarters and failed-tx seed variants all supported: larger 0.45 SOL
dip/breakout probes (usually bound by the 1%-of-reserve cap anyway),
0.50 SOL pyramid adds inside the first 100 slots only, a shallower
22-38% dip band on deeper curves (at least 40 SOL real reserve), the dip
bank raised to +35%, a 9% hard stop, a trailing stop armed at +5%, and
the 180-slot time exit softened to "stay only if up at least 5%".
Selectivity is unchanged and load-bearing: one fresh main-book entry per
7200 slots after an opening burst of three.

Three entry lanes, each a pure function of the recorded tape:

* Dip reversion (primary) -- a deep curve (real reserve at least 40 SOL)
  trading 22-38% below its ~4000-slot high while buyers are already
  stepping back in (last trade a buy, at least half of the last six
  trades buys, recent and 35-slot net flow non-negative/positive).
  Banks half at +35%; the rest trails wide.  Never averages down.
* Breakout momentum -- a matured curve with accelerating net inflow
  (at least max(2 SOL, reserve/15) over 35 slots) from at least seven
  distinct buyers, no wallet over 45% of gross buying, sells at most 30%
  of buys, price up 12-100% across the window and pinned near its high.
* Launch ignition -- a young curve (8-200 slots) with broad, heavy early
  inflow (at least 2.5 SOL over 18 slots from at least eight buyers,
  sells at most 25% of buys) and the creator has not sold.  Smallest
  probe (0.12 SOL, trimmed from 0.15 after slice testing): this lane
  chases the most fragile flow, so it risks the least per mint.

Pyramiding is earned-only: adds of up to 0.50 SOL inside the first 100
slots, only while already up at least 8%, only on a fresh 4% price
step-up since the last buy and only while 35-slot net flow exceeds
0.5 SOL, capped at 1.6 SOL per coin and 6 SOL committed overall.  The
dip lane never adds.  Exits: 9% hard stop, 10% trailing stop armed at
+5% (22% wide after banking), bank 40% at +45% on momentum lanes,
flow-collapse exit, and staged time exits at 180 / 450 / 1200 slots that
only proven runners survive.  Up to three entries per mint, 800-slot
re-entry cooldown, so a proven curve can be re-entered after a washout
instead of spending the pacing credit on an unproven one.

Guardrail probes (0.02 SOL round trips on liquid curves, sold as soon as
they land) keep the 20-coin round-trip bar cleared with margin even
though the selective main book only opens about a dozen coins; they are
paced against elapsed slots so the bar is met early, not at the flatten.
An equity-drawdown brake scales stakes to 60% past -18% and 35% past
-30% from peak equity, and fresh entries stop past -42%.

No clock, no randomness, no network, no writes: the same tape always
produces byte-identical orders.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (vendor shim; -P keeps the script dir off sys.path)

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- tape windows ----------------------------------------------------------
FLOW_WINDOW = 35         # breakout / dip confirmation window, slots
FAST_WINDOW = 18         # ignition / flow-collapse window, slots
TAPE_KEEP = 160          # slots of per-mint tape retained
HIGH_WINDOW = 4000       # slots behind the dip lane's reference high

# --- entry lanes -----------------------------------------------------------
DIP_MIN_REAL = 40        # SOL of real reserve a dip curve must still hold
DIP_MIN_DEPTH = 0.22     # dip depth band below the reference high
DIP_MAX_DEPTH = 0.38
BREAK_MIN_NET = 2 * SOL
BREAK_MIN_BUYERS = 7
BREAK_MAX_SHARE = 0.45   # largest wallet's share of gross buying
BREAK_MAX_SELL_RATIO = 0.30
IGNITE_MIN_NET = 5 * SOL // 2
IGNITE_MIN_BUYERS = 8
IGNITE_MAX_SELL_RATIO = 0.25

# --- sizing and pacing -----------------------------------------------------
DIP_PROBE = 45 * SOL // 100       # 0.45 SOL, usually cap-bound
BREAK_PROBE = 45 * SOL // 100
IGNITE_PROBE = 12 * SOL // 100    # 0.12 SOL on the most fragile lane
ADD_STEP = SOL // 2               # 0.50 SOL most one add may spend
ADD_WINDOW = 100                  # adds only this early, while it is hot
ADD_GAP = 12                      # slots between adds on one coin
MAX_PER_COIN = 16 * SOL // 10     # 1.6 SOL all-in ceiling per coin
MAX_COMMITTED = 6 * SOL
MIN_BUY = SOL // 50               # 0.02 SOL; also the guardrail probe size
ENTRY_PACE = 7200.0               # slots per fresh-entry credit
ENTRY_BURST = 3.0                 # opening burst of credits
MAX_ENTRIES_PER_MINT = 3
REENTRY_COOLDOWN = 800
BUY_SLIPPAGE_BPS = 2500
SELL_SLIPPAGE_BPS = 10000         # exits must fill

# --- exits -----------------------------------------------------------------
HARD_STOP = 0.91                  # exit at or below 91% of cost
TRAIL_ARM = 1.05                  # trailing stop arms at +5% of cost
TRAIL_KEEP = 0.90                 # exit below 90% of peak value once armed
BANKED_TRAIL_KEEP = 0.78          # wider trail after banking a partial
BANK_AT = 1.45                    # momentum lanes: bank 40% at +45%
DIP_BANK_AT = 1.35                # dip lane: bank half at +35%
TIME_EXIT_1 = (180, 1.05)         # (age in slots, value/cost needed to stay)
TIME_EXIT_2 = (450, 1.50)
FINAL_TIME_EXIT = (1200, 2.50)


def as_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class MintWatch:
    """Rolling per-mint state: recent flow, reference high, position plan."""

    __slots__ = ("created_slot", "creator", "creator_sold", "tape", "highs",
                 "recent_trades", "entries", "last_exit_slot", "lane",
                 "entry_slot", "peak_value", "banked", "last_buy_slot",
                 "last_buy_price", "probe_state")

    def __init__(self, slot, creator):
        self.created_slot = slot
        self.creator = creator
        self.creator_sold = False
        self.tape = deque()               # (slot, signed lamports, user, price)
        self.highs = deque()              # monotonic (slot, price); front is high
        self.recent_trades = deque(maxlen=8)
        self.entries = 0
        self.last_exit_slot = -10 ** 9
        self.lane = None
        self.entry_slot = None
        self.peak_value = 0.0
        self.banked = False
        self.last_buy_slot = -10 ** 9
        self.last_buy_price = 0.0
        self.probe_state = 0              # 0 none, 1 probe buy sent, 2 sell sent


class ConvexSprint:
    def __init__(self):
        self.watches = {}
        self.first_slot = None
        self.bought_mints = set()         # mints with a >=0.01 SOL buy sent
        self.peak_equity = float(10 * SOL)
        self.pending_sell = set()
        self.entry_credits = ENTRY_BURST
        self.last_credit_slot = None

    # -- tape ---------------------------------------------------------------
    def watch_for(self, mint, slot, creator=None):
        watch = self.watches.get(mint)
        if watch is None:
            watch = self.watches[mint] = MintWatch(slot, creator)
        elif creator and not watch.creator:
            watch.creator = creator
        return watch

    def ingest(self, state, batch):
        slot = batch.get("slot", state.slot)
        if self.first_slot is None:
            self.first_slot = slot
        touched = []
        for event in batch.get("events") or ():
            try:
                mint = event["mint"]
                kind = event.get("event")
                event_slot = as_int(event.get("slot"), slot)
                if kind == "CreateEvent":
                    self.watch_for(mint, event_slot,
                                   event.get("creator") or event.get("user"))
                    continue
                if kind != "TradeEvent":
                    continue
                watch = self.watch_for(mint, event_slot, event.get("creator"))
                curve = state.curves.get(mint)
                price = 0.0
                if curve is not None and curve.virtual_token_reserves > 0:
                    price = (curve.virtual_quote_reserves
                             / curve.virtual_token_reserves)
                amount = as_int(event.get("sol_amount")
                                or event.get("quote_amount"))
                signed = amount if event.get("is_buy") else -amount
                user = event.get("user") or ""
                watch.tape.append((event_slot, signed, user, price))
                watch.recent_trades.append(signed)
                if price > 0:
                    while watch.highs and watch.highs[-1][1] <= price:
                        watch.highs.pop()
                    watch.highs.append((event_slot, price))
                    while watch.highs and watch.highs[0][0] < event_slot - HIGH_WINDOW:
                        watch.highs.popleft()
                if watch.creator and user == watch.creator and not event.get("is_buy"):
                    watch.creator_sold = True
                while watch.tape and watch.tape[0][0] < event_slot - TAPE_KEEP:
                    watch.tape.popleft()
                touched.append(mint)
            except Exception:
                continue
        for fill in batch.get("fills") or ():
            try:
                if fill.get("side") == "sell":
                    self.pending_sell.discard(fill.get("mint"))
            except Exception:
                continue
        return touched

    @staticmethod
    def flow_window(watch, slot, span):
        """(net, gross buys, gross sells, buyers, biggest buyer share,
        first price, highest price, newer-half net, older-half net)."""
        net = buys = sells = 0
        per_buyer = {}
        first_price = high_price = 0.0
        midpoint = slot - span / 2.0
        newer = older = 0
        for trade_slot, signed, user, price in watch.tape:
            if trade_slot < slot - span:
                continue
            if price > 0:
                if first_price == 0.0:
                    first_price = price
                high_price = max(high_price, price)
            net += signed
            if trade_slot >= midpoint:
                newer += signed
            else:
                older += signed
            if signed > 0:
                buys += signed
                if user:
                    per_buyer[user] = per_buyer.get(user, 0) + signed
            else:
                sells -= signed
        share = (max(per_buyer.values()) / buys) if per_buyer and buys > 0 else 1.0
        return (net, buys, sells, len(per_buyer), share,
                first_price, high_price, newer, older)

    # -- valuation ------------------------------------------------------------
    @staticmethod
    def sell_value(state, mint, tokens):
        """Estimated proceeds of selling `tokens`, net of the 1.25% curve fee."""
        curve = state.curves.get(mint)
        if curve is None or tokens <= 0 or curve.virtual_token_reserves <= 0:
            return 0.0
        gross = (curve.virtual_quote_reserves * tokens
                 / (curve.virtual_token_reserves + tokens))
        return gross * 0.9875

    def equity(self, state):
        total = float(state.cash)
        for mint, holding in state.positions.items():
            total += self.sell_value(state, mint, holding.token_amount)
        return total

    # -- signals ----------------------------------------------------------------
    def signal(self, state, mint, slot):
        """Return (lane, score) if a lane fires on this mint, else None."""
        watch = self.watches[mint]
        curve = state.curves.get(mint)
        if curve is None or curve.complete or curve.virtual_token_reserves <= 0:
            return None
        real = curve.real_quote_reserves
        price = curve.virtual_quote_reserves / curve.virtual_token_reserves
        age = slot - watch.created_slot
        if (watch.entries >= MAX_ENTRIES_PER_MINT
                or slot - watch.last_exit_slot < REENTRY_COOLDOWN):
            return None

        # Dip reversion: deep curve, well off its high, flow already turning.
        while watch.highs and watch.highs[0][0] < slot - HIGH_WINDOW:
            watch.highs.popleft()
        if (age >= 200 and real >= DIP_MIN_REAL * SOL and watch.highs
                and len(watch.recent_trades) >= 6
                and watch.recent_trades[-1] > 0):
            high = watch.highs[0][1]
            depth = 1.0 - price / high if high > 0 else 0.0
            recent = list(watch.recent_trades)[-6:]
            if (DIP_MIN_DEPTH <= depth <= DIP_MAX_DEPTH
                    and sum(1 for s in recent if s > 0) >= 3
                    and sum(recent) >= 0
                    and self.flow_window(watch, slot, FLOW_WINDOW)[0] > 0):
                return "dip", 10.0 + depth * 10 + real / SOL / 10.0

        # Breakout: matured curve, accelerating broad inflow near its high.
        net, buys, sells, buyers, share, first_price, high_price, newer, older = \
            self.flow_window(watch, slot, FLOW_WINDOW)
        if (age >= 350 and 3 * SOL <= real <= 65 * SOL and first_price > 0
                and net >= max(BREAK_MIN_NET, real // 15)
                and buyers >= BREAK_MIN_BUYERS and share <= BREAK_MAX_SHARE
                and sells <= BREAK_MAX_SELL_RATIO * max(buys, 1)
                and 1.12 <= price / first_price <= 2.0
                and high_price > 0 and price >= 0.96 * high_price
                and newer > 0 and newer >= older):
            return "break", net / SOL + buyers

        # Launch ignition: young curve, heavy fresh inflow, creator still in.
        net, buys, sells, buyers, share, first_price, high_price, _, _ = \
            self.flow_window(watch, slot, FAST_WINDOW)
        if (8 <= age <= 200 and 3 * SOL <= real <= 30 * SOL
                and not watch.creator_sold and first_price > 0
                and net >= IGNITE_MIN_NET and buyers >= IGNITE_MIN_BUYERS
                and share <= BREAK_MAX_SHARE
                and sells <= IGNITE_MAX_SELL_RATIO * max(buys, 1)
                and price / first_price >= 1.10
                and high_price > 0 and price >= 0.96 * high_price):
            return "ignite", net / SOL + buyers
        return None

    # -- main ---------------------------------------------------------------------
    def on_batch(self, state, batch):
        try:
            return self._on_batch(state, batch)
        except Exception:
            return []

    def _on_batch(self, state, batch):
        slot = batch.get("slot", state.slot)
        touched = self.ingest(state, batch)
        caps = state.hello.get("caps", {})
        max_orders = caps.get("max_orders_per_batch", 16)
        max_open = caps.get("max_open_positions", 5)
        tx_fee = state.tx_fee_lamports()
        free_cash = state.free_cash_lamports()
        orders = []

        equity = self.equity(state)
        self.peak_equity = max(self.peak_equity, equity)
        drawdown = (1.0 - equity / self.peak_equity
                    if self.peak_equity > 0 else 0.0)
        stake_scale = 0.35 if drawdown > 0.30 else 0.6 if drawdown > 0.18 else 1.0

        pending_buy_cost = {}
        for pending in state.pending.values():
            if pending.order.get("side") == "buy":
                mint = pending.order["mint"]
                pending_buy_cost[mint] = (pending_buy_cost.get(mint, 0)
                                          + as_int(pending.order.get("quote_lamports")))
        committed = (sum(h.cost_lamports for h in state.positions.values())
                     + sum(pending_buy_cost.values()))

        def sell(mint, tokens, mark_pending=True):
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": tokens,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            if mark_pending:
                self.pending_sell.add(mint)

        # Exits first: they free position slots and cash for everything else.
        for mint in sorted(state.positions):
            if len(orders) >= max_orders or mint in self.pending_sell:
                continue
            holding = state.positions[mint]
            watch = self.watch_for(mint, slot)
            curve = state.curves.get(mint)
            if curve is not None and curve.complete:
                continue  # the harness closes completed curves itself
            value = self.sell_value(state, mint, holding.token_amount)
            cost = max(holding.cost_lamports, 1)
            watch.peak_value = max(watch.peak_value, value)
            if watch.entry_slot is None:
                watch.entry_slot = slot
            fast_net = self.flow_window(watch, slot, FAST_WINDOW)[0]
            real = curve.real_quote_reserves if curve else 0
            trail_keep = BANKED_TRAIL_KEEP if watch.banked else TRAIL_KEEP
            held_for = slot - watch.entry_slot
            closing = (
                value <= HARD_STOP * cost
                or (watch.peak_value >= TRAIL_ARM * cost
                    and value <= trail_keep * watch.peak_value)
                or (fast_net <= -max(3 * SOL // 2, real // 12)
                    and value <= 0.90 * watch.peak_value)
                or (held_for > TIME_EXIT_1[0] and value <= TIME_EXIT_1[1] * cost)
                or (held_for > TIME_EXIT_2[0] and value <= TIME_EXIT_2[1] * cost)
                or (held_for > FINAL_TIME_EXIT[0]
                    and value <= FINAL_TIME_EXIT[1] * cost))
            if closing:
                sell(mint, holding.token_amount)
                watch.last_exit_slot = slot
                watch.entry_slot = None
                watch.peak_value = 0.0
                watch.banked = False
                watch.probe_state = 0
            elif (not watch.banked and watch.lane == "dip"
                    and value >= DIP_BANK_AT * cost
                    and holding.token_amount > 2):
                # Bank half the dip bounce; the rest trails wide for the tail.
                sell(mint, holding.token_amount // 2, mark_pending=False)
                watch.banked = True
            elif (not watch.banked and value >= BANK_AT * cost
                    and holding.token_amount > 2):
                sell(mint, holding.token_amount * 2 // 5, mark_pending=False)
                watch.banked = True

        # Guardrail probes are sold as soon as they land.
        for mint in sorted(state.positions):
            watch = self.watches.get(mint)
            if (watch is not None and watch.probe_state == 1
                    and mint not in self.pending_sell
                    and len(orders) < max_orders):
                sell(mint, state.positions[mint].token_amount)
                watch.probe_state = 2
                watch.last_exit_slot = slot

        slots_free = max_open - state.committed_position_count()

        # Pyramid adds into proven strength only; never average down.
        for mint in sorted(state.positions):
            if len(orders) >= max_orders:
                break
            watch = self.watches.get(mint)
            curve = state.curves.get(mint)
            if watch is None or curve is None or curve.complete or watch.probe_state:
                continue
            if watch.lane == "dip":
                continue  # dip lane is one tranche
            holding = state.positions[mint]
            stake = holding.cost_lamports + pending_buy_cost.get(mint, 0)
            if stake >= MAX_PER_COIN * stake_scale:
                continue
            if slot - watch.last_buy_slot < ADD_GAP:
                continue
            if watch.entry_slot is not None and slot - watch.entry_slot > ADD_WINDOW:
                continue
            price = curve.virtual_quote_reserves / max(curve.virtual_token_reserves, 1)
            value = self.sell_value(state, mint, holding.token_amount)
            if value < 1.08 * max(holding.cost_lamports, 1):
                continue  # adds only while already in profit
            if watch.last_buy_price > 0 and price < 1.04 * watch.last_buy_price:
                continue  # needs a fresh price step-up since the last buy
            if self.flow_window(watch, slot, FLOW_WINDOW)[0] <= SOL // 2:
                continue
            amount = min(state.max_buy_lamports(mint),
                         int(ADD_STEP * stake_scale),
                         int(MAX_PER_COIN * stake_scale) - stake)
            if (amount < MIN_BUY or free_cash < amount + tx_fee
                    or committed + amount > MAX_COMMITTED):
                continue
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": amount,
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})
            free_cash -= amount + tx_fee
            committed += amount
            watch.last_buy_slot = slot
            watch.last_buy_price = price
            self.bought_mints.add(mint)

        # Fresh lane entries, best signal first, paced by the credit bucket.
        if self.last_credit_slot is None:
            self.last_credit_slot = slot
        self.entry_credits = min(
            ENTRY_BURST,
            self.entry_credits
            + max(0, slot - self.last_credit_slot) / ENTRY_PACE)
        self.last_credit_slot = slot
        if slots_free > 0 and drawdown <= 0.42 and self.entry_credits >= 1.0:
            candidates = []
            for mint in dict.fromkeys(touched):
                if mint in state.positions or mint in pending_buy_cost:
                    continue
                signal = self.signal(state, mint, slot)
                if signal:
                    candidates.append((signal[1], mint, signal[0]))
            candidates.sort(key=lambda item: (-item[0], item[1]))
            entered = 0
            probe_by_lane = {"dip": DIP_PROBE, "break": BREAK_PROBE,
                             "ignite": IGNITE_PROBE}
            for _score, mint, lane in candidates:
                if (slots_free <= 0 or len(orders) >= max_orders
                        or entered >= 2 or self.entry_credits < 1.0):
                    break
                probe = int(probe_by_lane[lane] * stake_scale)
                amount = min(state.max_buy_lamports(mint), probe)
                if (amount < MIN_BUY or free_cash < amount + tx_fee
                        or committed + amount > MAX_COMMITTED):
                    continue
                watch = self.watches[mint]
                curve = state.curves[mint]
                orders.append({"side": "buy", "mint": mint,
                               "quote_lamports": amount,
                               "max_slippage_bps": BUY_SLIPPAGE_BPS})
                free_cash -= amount + tx_fee
                committed += amount
                slots_free -= 1
                watch.entries += 1
                entered += 1
                self.entry_credits -= 1.0
                watch.lane = lane
                watch.entry_slot = slot
                watch.peak_value = 0.0
                watch.banked = False
                watch.last_buy_slot = slot
                watch.last_buy_price = (curve.virtual_quote_reserves
                                        / max(curve.virtual_token_reserves, 1))
                self.bought_mints.add(mint)

        # Guardrail probes: the selective main book opens about a dozen
        # coins, so these 0.02 SOL round trips on liquid curves are what
        # clear the 20-coin bar, paced to be done well before the flatten.
        elapsed = slot - (self.first_slot or slot)
        needed = 0
        if elapsed > 4000:
            needed = 8
        if elapsed > 10000:
            needed = 14
        if elapsed > 20000:
            needed = 20
        if elapsed > 35000:
            needed = 26
        probe_active = any(w.probe_state == 1 for w in self.watches.values())
        if (needed and len(self.bought_mints) < needed and not probe_active
                and slots_free > 0 and len(orders) < max_orders):
            best = None
            for mint in dict.fromkeys(touched):
                if mint in state.positions or mint in self.bought_mints:
                    continue
                curve = state.curves.get(mint)
                if curve is None or curve.complete \
                        or curve.real_quote_reserves < 5 * SOL:
                    continue
                if state.max_buy_lamports(mint) >= MIN_BUY:
                    best = mint
                    break
            if best is not None and free_cash >= MIN_BUY + tx_fee:
                orders.append({"side": "buy", "mint": best,
                               "quote_lamports": MIN_BUY,
                               "max_slippage_bps": BUY_SLIPPAGE_BPS})
                self.watches[best].probe_state = 1
                self.bought_mints.add(best)

        return orders[:max_orders]


_bot = ConvexSprint()


def on_batch(state, batch):
    return _bot.on_batch(state, batch)


if __name__ == "__main__":
    makefun_bot.run(on_batch)
