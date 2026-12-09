"""Pump.fun 6H paper bot: fresh-breakout entries with managed exits.

The replay streams pump.fun bonding-curve events for six hours. Most new
coins dump within minutes, so this bot never buys and holds: it enters only
coins that spike shortly after creation, then manages every position with a
take-profit, a trailing stop, a stop-loss and a stale exit, so the five open
slots keep rotating to fresh coins.

Entry (decided once per coin, in first-seen order):
  * within ~8 minutes of its CreateEvent, the curve price has risen at
    least +2% with 2 or more trades, or at least +5% on any trade count;
  * skip any coin whose creator has already sold into the launch, and
    any launch bundled by more than 1 distinct non-creator buyer;
  * buy up to 0.10 SOL, clipped by the 1%-of-real-reserves size cap and
    never below the 0.01 SOL guardrail minimum; one buy per mint, at most
    5 open positions.

Exit (checked every batch, against the position's net liquidation value
after the 95 + 30 bps curve fees and the tx fee, versus its cost basis):
  * bank half at +8%, take profit on the rest at +15%,
  * trailing stop armed at +10%: sell once the value gives back 5 points
    from its peak,
  * stop-loss at -8%,
  * stale exit: under +10% after ~4 minutes, or any position older than
    ~10 minutes, sells so the slot can rotate to a fresh coin.

Determinism: no clock, no environment, no randomness. Every decision uses
integer math on the reserves the harness reports, and coins are visited in
first-seen order, so two runs produce byte-identical action logs.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL
BPS = 10_000
CURVE_FEE_BPS = 125  # protocol 95 + creator 30 bps charged on a sell

# --- Tunables (lamports / basis points / slots) ---------------------------
STAKE_LAMPORTS = SOL // 10          # 0.10 SOL target per entry
MIN_BUY_LAMPORTS = SOL // 100      # 0.01 SOL: guardrail minimum round trip
ENTRY_WINDOW_SLOTS = 1200          # ~8 min after creation (~0.4 s / slot)
ENTRY_MIN_TRADES = 2
ENTRY_MAX_BUYERS = 1             # at most 1 distinct non-creator buyer: a launch bundled by many wallets is a dump in waiting
ENTRY_RISE_BPS = 200               # +2% with enough trades
ENTRY_SPIKE_BPS = 500              # +5% regardless of trade count
TAKE_PROFIT_BPS = 11_500           # +15%
PARTIAL_TP_BPS = 10_800             # sell half at +8%
TRAIL_ARM_BPS = 11_000             # arm the trailing stop at +10%
TRAIL_GIVEBACK_BPS = 500           # sell 5 points below the peak
STOP_LOSS_BPS = 9200               # -8%
STALE_SLOTS = 600                  # ~4 min without progress -> exit
HARD_STALE_SLOTS = 1500            # ~10 min -> exit no matter what
STALE_CEILING_BPS = 11_000         # stale only while under +10%
BUY_SLIPPAGE_BPS = 3000
SELL_SLIPPAGE_BPS = 5000

# --- Per-run books (insertion-ordered dicts: deterministic iteration) -----
# mint -> [created_slot, create_vq, create_vt, trade_count, decided, creator, dev_sold, buyers]
seen = {}
# mint -> [buy_slot, peak_value_bps, took_partial]
open_trades = {}


def _ratio_bps(top_vq, top_vt, base_vq, base_vt):
    """(top_vq / top_vt) / (base_vq / base_vt) in basis points, integer math."""
    if top_vt <= 0 or base_vq <= 0 or base_vt <= 0:
        return 0
    return (top_vq * base_vt * BPS) // (top_vt * base_vq)


def _net_value_lamports(tokens, vq, vt, tx_fee):
    """What selling `tokens` against (vq, vt) pays after curve fees and one tx fee."""
    if tokens <= 0 or vt <= 0:
        return 0
    gross = (tokens * vq) // (vt + tokens)
    fee = (gross * CURVE_FEE_BPS + BPS - 1) // BPS
    return gross - fee - tx_fee


def _mints_with_pending_sell(state):
    mints = set()
    for pending in state.pending.values():
        if pending.order["side"] == "sell":
            mints.add(pending.order["mint"])
    return mints


def _exits(state):
    """Sell orders for held positions that hit an exit rule this batch."""
    orders = []
    tx_fee = state.tx_fee_lamports()
    selling = _mints_with_pending_sell(state)
    for mint, holding in list(state.positions.items()):
        if mint in selling:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if curve.virtual_token_reserves <= 0 or holding.cost_lamports <= 0:
            continue
        trade = open_trades.get(mint)
        if trade is None:
            # A position we did not open (e.g. filled before bookkeeping
            # caught up): track it from now on at its cost basis.
            trade = [state.slot, BPS, False]
            open_trades[mint] = trade
        value = _net_value_lamports(
            holding.token_amount,
            curve.virtual_quote_reserves,
            curve.virtual_token_reserves,
            tx_fee,
        )
        basis = holding.cost_lamports
        if basis <= 0:
            continue
        value_bps = (value * BPS) // basis
        if value_bps > trade[1]:
            trade[1] = value_bps
        age = state.slot - trade[0]
        if not trade[2] and value_bps >= PARTIAL_TP_BPS:
            # Bank half at +8%: locks in a gain on coins that spike and
            # fade, while the rest rides the trailing stop.
            half = holding.token_amount // 2
            if 0 < half < holding.token_amount:
                orders.append(
                    {
                        "side": "sell",
                        "mint": mint,
                        "token_amount": half,
                        "max_slippage_bps": SELL_SLIPPAGE_BPS,
                    }
                )
                trade[2] = True
                continue
        take_profit = value_bps >= TAKE_PROFIT_BPS
        trailing = trade[1] >= TRAIL_ARM_BPS and value_bps <= trade[1] - TRAIL_GIVEBACK_BPS
        stopped = value_bps <= STOP_LOSS_BPS
        stale = (age >= STALE_SLOTS and value_bps < STALE_CEILING_BPS) or age >= HARD_STALE_SLOTS
        if take_profit or trailing or stopped or stale:
            orders.append(
                {
                    "side": "sell",
                    "mint": mint,
                    "token_amount": holding.token_amount,
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                }
            )
    return orders


def _entries(state, batch):
    """Buy orders for fresh coins showing an early breakout this batch."""
    caps = state.hello["caps"]
    tx_fee = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    slots_open = caps["max_open_positions"] - state.committed_position_count()
    orders = []
    for event in batch["events"]:
        mint = event["mint"]
        kind = event["event"]
        if kind == "CreateEvent":
            curve = state.curves.get(mint)
            if curve is not None and curve.virtual_token_reserves > 0:
                seen[mint] = [
                    event["slot"],
                    curve.virtual_quote_reserves,
                    curve.virtual_token_reserves,
                    0,
                    False,
                    event.get("creator"),
                    False,
                    set(),
                ]
            continue
        coin = seen.get(mint)
        if coin is None or coin[4]:
            continue
        if kind == "TradeEvent":
            coin[3] += 1
            # The creator selling into the launch is a rug tell: never buy.
            if not event.get("is_buy") and event.get("user") == coin[5]:
                coin[6] = True
            elif event.get("is_buy") and event.get("user") != coin[5]:
                coin[7].add(event.get("user"))
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            coin[4] = True
            continue
        if coin[6]:
            coin[4] = True
            continue
        if len(coin[7]) > ENTRY_MAX_BUYERS:
            coin[4] = True
            continue
        if state.slot - coin[0] > ENTRY_WINDOW_SLOTS:
            coin[4] = True
            continue
        if curve.virtual_token_reserves <= 0 or coin[1] <= 0 or coin[2] <= 0:
            continue
        rise_bps = _ratio_bps(
            curve.virtual_quote_reserves,
            curve.virtual_token_reserves,
            coin[1],
            coin[2],
        )
        if rise_bps <= 0:
            continue
        rise_bps -= BPS
        momentum = rise_bps >= ENTRY_RISE_BPS and coin[3] >= ENTRY_MIN_TRADES
        spike = rise_bps >= ENTRY_SPIKE_BPS and coin[3] >= 1
        if not (momentum or spike):
            continue
        coin[4] = True
        if slots_open <= 0 or len(orders) >= caps["max_orders_per_batch"]:
            continue
        cap = state.max_buy_lamports(mint)
        amount = min(cap, STAKE_LAMPORTS)
        if amount < MIN_BUY_LAMPORTS or free < amount + tx_fee:
            continue
        orders.append(
            {
                "side": "buy",
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            }
        )
        open_trades[mint] = [state.slot, BPS, False]
        free -= amount + tx_fee
        slots_open -= 1
    return orders


def on_batch(state, batch):
    # Drop exit books for positions that are gone and have no buy pending.
    pending_buys = {
        p.order["mint"] for p in state.pending.values() if p.order["side"] == "buy"
    }
    for mint in list(open_trades):
        if mint not in state.positions and mint not in pending_buys:
            del open_trades[mint]
    orders = _exits(state)
    orders.extend(_entries(state, batch))
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
