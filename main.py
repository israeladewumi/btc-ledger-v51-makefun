#!/usr/bin/env python3
"""BTC Ledger v5.1 entry for the make.fun bounty
"BTC Ledger: Trade 3 Assets, Keep the Most BTC"
(u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4).

Wire format (agent-fun/btc-ledger/v1): one candle per line as
newline-delimited JSON on stdin, BTC-quoted integer prices in pBTC
units for ETH, SOL and RAY; exactly one decision line per input line
on stdout, either a hold or a buy/sell with a whole-number percentage
between 20 and 100.

Score is final BTC times one minus the worst drawdown over 288
quarter-hour steps, 0.3% fee per fill, 20% minimum trade. Drawdown
is charged against the whole final balance, so the bot holds BTC
cash by default. It takes one minimal round trip for the filled-
trade rule (20% into the quietest dipping asset, held one step
behind a 2% crash guard) and otherwise only compounds inside
confirmed broad ETH trends: 12h gain above 4.75% with every asset
up over 2%, strength and efficiency confirmation, top momentum
rank, pullback or breakout-thrust timing, nothing after step 250.
SOL and RAY trend entries are off; their strength reverted in
walk-forward testing. Size is a risk budget over stop distance,
stepped down as drawdown grows, multiplied in calm clean-path
trends. Winners are pyramided at new highs and partly banked at
+1.5%. Exits centre on the drawdown factor: volatility-scaled
stops, a shock exit that only fires while losing, flip/fade/time
exits, rotation, flattening at step 287, drawdown brakes.
Decisions run against an exact replica of the grader's ledger
(next-step fills at the open, floored fees, equity at latest
closes). Standard library only, deterministic.
"""
import json
import math
import sys

UNIT = 10 ** 12                     # pBTC units per BTC
ASSETS = ("ETH", "SOL", "RAY")
TOTAL_STEPS = 288
ROOT8, ROOT24, ROOT48 = math.sqrt(8.0), math.sqrt(24.0), math.sqrt(48.0)

SETTINGS = {
    "warmup": 48,
    # mandatory round trip: dip-timed, quietest asset, held one step
    "fb_step": 100, "fb_force_step": 220, "fb_vol_max": 0.0030, "fb_dip": -0.001,
    "fb_hold": 1, "fb_stop": 0.02, "fb_mode": "dipquiet",
    # broad-trend entry gates (12h return mode)
    "entry_mode": "r48", "z_min": 2.3, "ts_min": 0.85, "er_min": 0.25,
    "r48_min": 0.02, "r48_min_eth": 0.0475, "r48_min_sol": 0.05, "r48_min_ray": 0.06,
    "z48_floor": 1.5, "br_min": 3, "br_ret": 0.02, "rank_first": True,
    "vol_max": 0.006, "mom8_positive": True, "last_entry_step": 250,
    # sizing: risk budget over stop distance, drawdown-governed
    "risk_budget": 0.004, "risk_mult_sol": 0.0, "risk_mult_ray": 0.0,
    "pullback_mode": "r8neg_or_break", "size_cap": 70, "exposure_cap": 0.90,
    "gov_tiers": ((0.01, 1.0), (0.02, 0.7), (0.03, 0.45)),
    "qual_mult": 2.2, "qual_vol_max": 0.004, "qual_er_min": 0.35,
    # exits
    "stop_k": 5.0, "stop_min": 0.018, "stop_max": 0.035, "trail_gain_min": 0.0,
    "trail_cap": None, "trail_lock_gain": 0.02, "late_stop_mult": 1.0,
    "late_stop_step": 240, "shock_k": 3.0, "shock_abs": 0.012, "shock_gain_max": 0.0,
    "shock4": -9.0, "ema_flip_enabled": True, "z_exit": 0.5, "tp_gain": None,
    "time_exit": 120, "flatten_step": 287, "scale_enabled": True,
    "scale_gain": 0.015, "scale_pct": 20,
    # pyramiding, rotation, re-entry
    "pyr_enabled": True, "pyr_gain": 0.004, "pyr_max": 3, "pyr_frac": 1.0,
    "rot_enabled": True, "rot_margin": 1.0, "reentry_z_add": 0.3,
    # optional modules, both off after testing
    "tail_enabled": False, "tail_z": 2.5, "tail_ts": 0.9, "tail_size": 25,
    "tail_stop": 0.03, "tail_trail": 0.02, "tail_time": 48, "tail_max": 2,
    "tail_vol_max": 0.009, "dip_enabled": False, "dip_r96": -0.06,
    "dip_need_bounce": False, "dip_size": 25, "dip_stop": 0.012,
    "dip_target": 0.018, "dip_time_exit": 40, "dip_last_step": 200,
    "dip_max_entries": 2,
    # brakes and discipline
    "brake_dd": 0.015, "brake_cooldown": 48, "brake2_dd": 0.035,
    "max_entries": 3, "cooldown": 24,
}


def units_value(quantity, price):
    """BTC value in pBTC units of a quantity at a pBTC price."""
    return quantity * price // UNIT


def net_of_fee(amount):
    """What remains after the 0.3% fill fee, floored like the engine."""
    return amount * 9970 // 10000


def stop_distance(cfg, volatility):
    """Volatility-scaled stop width, clamped to the allowed band."""
    if volatility is None:
        return cfg["stop_min"]
    return min(max(cfg["stop_k"] * volatility, cfg["stop_min"]), cfg["stop_max"])


class Position:
    """Book-keeping for one asset's open position and its cooldown."""
    __slots__ = ("entry_step", "entry_price", "peak_price", "kind",
                 "cooldown_until", "adds", "stop_used", "stopped_z",
                 "exit_reason", "scaled_out")

    def __init__(self):
        self.entry_step, self.entry_price, self.peak_price = -10 ** 9, 0.0, 0.0
        self.kind, self.cooldown_until, self.adds = None, -1, 0
        self.stop_used, self.stopped_z = 0.0, None
        self.exit_reason, self.scaled_out = None, False


class DecisionEngine:
    """Pure decision logic. The ledger wrapper owns cash, quantities
    and fills, and reports fills, expiries and step-close equity back
    here. Snapshots only contain lines already seen, so decisions
    stay causal."""

    def __init__(self, overrides=None):
        cfg = dict(SETTINGS)
        if overrides:
            cfg.update(overrides)
        self.cfg = cfg
        self.positions = {a: Position() for a in ASSETS}
        self.equity_peak, self.equity_step = 1.0, 1.0
        self.brake_until, self.hard_brake = -1, False
        self.entry_count = self.dip_count = self.tail_count = 0
        self.fallback_stage, self.fallback_step = 0, -1  # stage: 0 pending, 1 bought, 2 done
        self.rotation_target, self.rotation_deadline = None, -1

    def note_step_equity(self, equity_ratio):
        self.equity_step = float(equity_ratio)
        if self.equity_step > self.equity_peak: self.equity_peak = self.equity_step

    def record_fill(self, asset, side, price, step, kind, closed=False):
        pos = self.positions[asset]
        if side == "buy":
            if pos.kind is None:
                pos.entry_step, pos.kind = step, kind
                pos.entry_price = pos.peak_price = float(price)
                pos.adds, pos.scaled_out = 0, False
            else: pos.adds += 1    # a pyramid add, not a new position
        elif closed:
            finished_fallback = pos.kind == "fallback"
            pos.kind, pos.cooldown_until = None, step + self.cfg["cooldown"]
            if finished_fallback and self.fallback_stage == 1:
                self.fallback_stage = 2

    def record_expiry(self, asset, kind):
        # a fallback buy whose fill candle never arrived may retry
        if kind == "fallback" and self.fallback_stage == 1:
            self.fallback_stage = 0

    def governor(self, drawdown):
        """Size factor stepping down as drawdown deepens, zero once
        the brake level is touched."""
        factor = 1.0
        for threshold, tier_factor in self.cfg["gov_tiers"]:
            if drawdown >= threshold: factor = tier_factor
        return 0.0 if drawdown >= self.cfg["brake_dd"] else factor

    def breadth(self, features):
        """How many assets are up more than the breadth bar over 12h."""
        count = 0
        for asset in ASSETS:
            snap = features.get(asset)
            if snap is not None and snap["r48"] is not None and snap["r48"] > self.cfg["br_ret"]: count += 1
        return count

    def momentum_rank(self, features, asset):
        """0 when this asset holds the strongest 48-step z-score."""
        mine = features[asset]["z48"]
        if mine is None: return 99
        ahead = 0
        for other in ASSETS:
            if other == asset: continue
            snap = features.get(other)
            if snap is not None and snap["z48"] is not None and snap["z48"] > mine: ahead += 1
        return ahead

    def asset_risk(self, asset):
        if asset == "SOL": return self.cfg["risk_mult_sol"]
        if asset == "RAY": return self.cfg["risk_mult_ray"]
        return 1.0

    def order_size(self, asset, volatility, drawdown, room_pct, cash_pct,
                   fraction=1.0, quality=False):
        """Risk budget over stop distance as a whole percentage of
        equity, clamped by cap, room and cash; None under the floor."""
        cfg = self.cfg
        width = stop_distance(cfg, volatility)
        raw = cfg["risk_budget"] * self.asset_risk(asset) * fraction / width * 100.0
        if quality and cfg["qual_mult"] is not None:
            # calm, clean-path trends showed the smallest adverse
            # excursion in testing, so the same budget buys more there
            raw *= cfg["qual_mult"]
        raw *= self.governor(drawdown)
        size = max(20, min(int(raw), cfg["size_cap"]))
        size = min(size, room_pct, cash_pct)
        return size if size >= 20 else None

    def choose(self, asset, feat, features, portfolio):
        cfg = self.cfg
        step = portfolio["step"]
        pos = self.positions[asset]
        close = feat["close"]
        held = portfolio["holding"][asset]
        if held and close > pos.peak_price: pos.peak_price = close
        reference = max(self.equity_peak, self.equity_step)
        drawdown = 1.0 - portfolio["E"] / reference if reference > 0 else 0.0
        # room also reserves space for buys still waiting to fill, or
        # same-step entries would each see the whole cap as free
        room_pct = int((cfg["exposure_cap"] - portfolio["invested_frac"]
                        - portfolio.get("pending_frac", 0.0)) * 100)
        cash_pct = portfolio["cash_pct"]

        if held and pos.kind == "fallback":
            if (cfg["fb_stop"] is not None and pos.entry_price > 0
                    and close < pos.entry_price * (1.0 - cfg["fb_stop"])):
                pos.exit_reason = "fallback_stop"
                return ("sell", 100)
            if step >= self.fallback_step + cfg["fb_hold"]:
                pos.exit_reason = "fallback"
                return ("sell", 100)
            return ("hold",)

        if held:
            return self.manage_open(asset, feat, features, portfolio, pos, drawdown, room_pct, cash_pct)
        if step < cfg["warmup"]: return ("hold",)

        # the mandatory round trip, timed on a dip in the quietest asset
        if portfolio["trades"] == 0 and self.fallback_stage == 0 and step >= cfg["fb_step"]:
            vols = {a: features[a]["vol48"] for a in ASSETS
                    if features.get(a) is not None and features[a]["vol48"] is not None}
            if vols:
                forced = step >= cfg["fb_force_step"]
                if cfg["fb_mode"] == "dipquiet" and not forced:
                    dipping = {a: v for a, v in vols.items() if features[a]["r1"] < cfg["fb_dip"]}
                    quiet = min(dipping, key=dipping.get) if dipping else None
                    if quiet is not None and asset == quiet and vols[quiet] <= cfg["fb_vol_max"]:
                        self.fallback_stage, self.fallback_step = 1, step
                        return ("buy", 20, "fallback")
                else:
                    quiet = min(vols, key=vols.get)
                    if (asset == quiet and (feat["r1"] < cfg["fb_dip"] or forced)
                            and (vols[quiet] <= cfg["fb_vol_max"] or forced)):
                        self.fallback_stage, self.fallback_step = 1, step
                        return ("buy", 20, "fallback")

        if (self.entry_count >= cfg["max_entries"] or step <= self.brake_until
                or self.hard_brake or step <= pos.cooldown_until
                or room_pct < 20 or cash_pct < 20 or self.governor(drawdown) <= 0):
            return ("hold",)

        z48, ts, er48, r48 = feat["z48"], feat["ts"], feat["er48"], feat["r48"]
        if z48 is None or ts is None or er48 is None or r48 is None: return ("hold",)
        vol = feat["vol48"]

        z_needed = (max(cfg["z_min"], pos.stopped_z + cfg["reentry_z_add"])
                    if pos.stopped_z is not None else cfg["z_min"])
        rotation_ok = self.rotation_target == asset and step <= self.rotation_deadline
        # a pullback entry mode supplies its own timing condition in
        # place of the plain positive-momentum requirement
        momentum_ok = (feat["r8"] is not None and feat["r8"] > 0
                       or not cfg["mom8_positive"] or cfg["pullback_mode"] != "none")
        shared_ok = (step <= cfg["last_entry_step"] and ts >= cfg["ts_min"]
                     and er48 >= cfg["er_min"] and feat["ema_up"] and momentum_ok
                     and self.breadth(features) >= cfg["br_min"])
        if cfg["entry_mode"] == "r48":
            # a large 12h gain while everything already rises, with a
            # z floor so the gain is not merely volatility noise
            r_needed = {"ETH": cfg["r48_min_eth"], "SOL": cfg["r48_min_sol"],
                        "RAY": cfg["r48_min_ray"]}[asset]
            if pos.stopped_z is not None: r_needed = r_needed + 0.01
            trend_ok = shared_ok and r48 >= r_needed and z48 >= cfg["z48_floor"]
        else:
            trend_ok = shared_ok and z48 >= z_needed and r48 >= cfg["r48_min"]
        if trend_ok and cfg["rank_first"] and not rotation_ok: trend_ok = self.momentum_rank(features, asset) == 0
        if trend_ok and ((cfg["vol_max"] is not None and vol is not None and vol > cfg["vol_max"])
                         or self.asset_risk(asset) <= 0):
            trend_ok = False
        if trend_ok and cfg["pullback_mode"] != "none":
            dipped = feat["r8"] is not None and feat["r8"] < 0
            off_high = feat.get("dd_high") is not None and feat["dd_high"] <= -0.005
            # each mode names its timing test; r8neg_or_break takes
            # the pullback dip or a decisive 8-step thrust, skipping
            # the mediocre entries in between
            trend_ok = {"r8neg": dipped, "ddhigh": off_high,
                        "either": dipped or off_high,
                        "r8neg_or_break": dipped or (feat["r8"] is not None and feat["r8"] >= 0.01),
                        }.get(cfg["pullback_mode"], trend_ok)
        if trend_ok:
            quality = vol is not None and vol <= cfg["qual_vol_max"] and er48 >= cfg["qual_er_min"]
            size = self.order_size(asset, vol, drawdown, room_pct, cash_pct, quality=quality)
            if size is not None:
                self.entry_count += 1
                pos.stop_used, pos.stopped_z = stop_distance(cfg, vol), None
                if rotation_ok: self.rotation_target = None
                return ("buy", size, "trend")

        # extreme-momentum tail entry, off in the shipped settings
        if (cfg["tail_enabled"] and self.tail_count < cfg["tail_max"]
                and step <= cfg["last_entry_step"] and z48 >= cfg["tail_z"]
                and ts >= cfg["tail_ts"] and er48 >= cfg["er_min"] and feat["ema_up"]
                and self.breadth(features) >= 2
                and (vol is None or vol <= cfg["tail_vol_max"])
                and drawdown < cfg["brake_dd"]):
            size = min(cfg["tail_size"], room_pct, cash_pct)
            if size >= 20:
                self.tail_count += 1
                return ("buy", size, "tail")

        # capitulation dip entry, also off
        if (cfg["dip_enabled"] and self.dip_count < cfg["dip_max_entries"]
                and step <= cfg["dip_last_step"] and feat["r96"] is not None
                and feat["r96"] <= cfg["dip_r96"]
                and (feat["r8"] is not None and feat["r8"] > 0 or not cfg["dip_need_bounce"])
                and (feat["z8"] is None or feat["z8"] > -2.5)):
            size = min(cfg["dip_size"], room_pct, cash_pct)
            if size >= 20:
                self.entry_count += 1
                self.dip_count += 1
                return ("buy", size, "dip")
        return ("hold",)

    def manage_open(self, asset, feat, features, portfolio, pos, drawdown, room_pct, cash_pct):
        cfg = self.cfg
        step = portfolio["step"]
        close = feat["close"]
        vol = feat["vol48"]

        def close_out(reason="exit", stopped_z=None):
            pos.exit_reason = reason
            if stopped_z is not None:
                pos.stopped_z = stopped_z
            return ("sell", 100)

        if step >= cfg["flatten_step"]: return close_out("flatten")
        if drawdown >= cfg["brake2_dd"]:
            self.hard_brake, self.brake_until = True, TOTAL_STEPS + 1
            return close_out("brake2", feat["z48"])
        if drawdown >= cfg["brake_dd"]:
            self.brake_until = max(self.brake_until, step + cfg["brake_cooldown"])
            return close_out("brake", feat["z48"])

        if pos.kind == "dip":
            if pos.entry_price > 0 and close >= pos.entry_price * (1.0 + cfg["dip_target"]): return close_out("dip_target")
            if pos.entry_price > 0 and close < pos.entry_price * (1.0 - cfg["dip_stop"]): return close_out("dip_stop", feat["z48"])
            if step - pos.entry_step >= cfg["dip_time_exit"]: return close_out("dip_time")
            return ("hold",)
        if pos.kind == "tail":
            gain = close / pos.entry_price - 1.0 if pos.entry_price > 0 else 0.0
            if pos.entry_price > 0 and close < pos.entry_price * (1.0 - cfg["tail_stop"]): return close_out("tail_stop", feat["z48"])
            if gain >= 0.01 and pos.peak_price > 0 and close < pos.peak_price * (1.0 - cfg["tail_trail"]): return close_out("tail_trail", feat["z48"])
            if (vol is not None and feat["r1"] <= -cfg["shock_k"] * vol
                    and feat["r1"] <= -cfg["shock_abs"] and gain <= cfg["shock_gain_max"]): return close_out("tail_shock", feat["z48"])
            if cfg["ema_flip_enabled"] and not feat["ema_up"]: return close_out("tail_flip", feat["z48"])
            if step - pos.entry_step >= cfg["tail_time"]: return close_out("tail_time")
            return ("hold",)

        # trend position exits
        width = stop_distance(cfg, vol)
        if step >= cfg["late_stop_step"]: width = min(width * cfg["late_stop_mult"], 0.06)
        gain = close / pos.entry_price - 1.0 if pos.entry_price > 0 else 0.0
        if cfg["tp_gain"] is not None and gain >= cfg["tp_gain"]: return close_out("take_profit")
        if cfg["scale_enabled"] and not pos.scaled_out and gain >= cfg["scale_gain"]:
            # bank part of the win: the sold slice can no longer be
            # given back, so the taxed peak drawdown shrinks while the
            # remainder keeps its trend exposure
            pos.scaled_out, pos.exit_reason = True, "scale_out"
            return ("sell", cfg["scale_pct"])
        trail_width = width
        if cfg["trail_cap"] is not None and gain >= cfg["trail_lock_gain"]:
            trail_width = min(width, cfg["trail_cap"])
        if gain >= cfg["trail_gain_min"] and pos.peak_price > 0 and close < pos.peak_price * (1.0 - trail_width):
            return close_out("trail_stop", feat["z48"])
        if pos.entry_price > 0 and close < pos.entry_price * (1.0 - width): return close_out("entry_stop", feat["z48"])
        # one violent candle, large against volatility and absolutely,
        # ends a losing position; winners ride through such noise
        if (vol is not None and feat["r1"] <= -cfg["shock_k"] * vol
                and feat["r1"] <= -cfg["shock_abs"] and gain <= cfg["shock_gain_max"]):
            return close_out("shock", feat["z48"])
        if feat["r4"] is not None and feat["r4"] <= cfg["shock4"]: return close_out("shock4", feat["z48"])
        if cfg["ema_flip_enabled"] and not feat["ema_up"]: return close_out("ema_flip", feat["z48"])
        if feat["z48"] is not None and feat["z48"] < cfg["z_exit"] and feat["r8"] is not None and feat["r8"] < 0: return close_out("z_fade", feat["z48"])
        if step - pos.entry_step >= cfg["time_exit"]: return close_out("time_exit")

        # rotate when another trend is clearly stronger and this fades
        if cfg["rot_enabled"] and feat["z48"] is not None:
            best_asset, best_z = None, None
            for other in ASSETS:
                if other == asset: continue
                snap = features.get(other)
                if snap is not None and snap["z48"] is not None and (best_z is None or snap["z48"] > best_z):
                    best_asset, best_z = other, snap["z48"]
            fading = (feat["ts"] is not None and feat["ts"] < cfg["ts_min"]) or (feat["r8"] is not None and feat["r8"] < 0)
            rotation_floor = cfg["z48_floor"] if cfg["entry_mode"] == "r48" else cfg["z_min"]
            if (best_asset is not None and best_z >= rotation_floor
                    and best_z >= feat["z48"] + cfg["rot_margin"] and fading
                    and not portfolio["holding"][best_asset]
                    and self.asset_risk(best_asset) > 0):
                self.rotation_target, self.rotation_deadline = best_asset, step + 4
                return close_out("rotation", feat["z48"])

        # add to a winner that is making new highs
        pyramid_floor = (cfg["z48_floor"] - 0.3) if cfg["entry_mode"] == "r48" else (cfg["z_min"] - 0.3)
        if (cfg["pyr_enabled"] and pos.adds < cfg["pyr_max"]
                and feat["ts"] is not None and feat["ts"] >= cfg["ts_min"]
                and feat["z48"] is not None and feat["z48"] >= pyramid_floor
                and pos.entry_price > 0 and close >= pos.entry_price * (1.0 + cfg["pyr_gain"])
                and close >= pos.peak_price * 0.999 and step <= cfg["last_entry_step"]
                and self.governor(drawdown) > 0):
            quality = (vol is not None and vol <= cfg["qual_vol_max"]
                       and feat["er48"] is not None and feat["er48"] >= cfg["qual_er_min"])
            size = self.order_size(asset, vol, drawdown, room_pct, cash_pct,
                                   fraction=cfg["pyr_frac"], quality=quality)
            if size is not None: return ("buy", size, "trend")
        return ("hold",)


class LedgerBot:
    """Replays the grader's ledger exactly and hands each candle's
    snapshot to the engine. Fills settle at the next step's open;
    equity values open quantities at the latest closes."""

    def __init__(self, overrides=None):
        self.engine = DecisionEngine(overrides)
        self.cash, self.last_equity = UNIT, UNIT
        self.quantities = {a: 0 for a in ASSETS}
        self.latest_close, self.features = {}, {}
        self.pending = {a: None for a in ASSETS}
        self.close_hist = {a: [] for a in ASSETS}
        self.log_hist = {a: [] for a in ASSETS}
        self.return_hist = {a: [] for a in ASSETS}
        self.ema_fast = {a: None for a in ASSETS}
        self.ema_slow = {a: None for a in ASSETS}
        self.current_t, self.step, self.filled_trades = None, -1, 0
        self.alpha_fast, self.alpha_slow = 2.0 / 9.0, 2.0 / 33.0

    def total_equity(self):
        total = self.cash
        for asset in ASSETS:
            if asset in self.latest_close and self.quantities[asset]: total += units_value(self.quantities[asset], self.latest_close[asset])
        return total

    def settle_pending(self, asset, open_price):
        order = self.pending[asset]
        if order is None: return
        self.pending[asset] = None
        side, amount, decided_step, kind = order
        if self.step != decided_step + 1:
            # the fill candle is not the very next step: order lapses
            self.engine.record_expiry(asset, kind)
            return
        if side == "buy":
            bought = net_of_fee(amount) * UNIT // open_price
            if bought == 0:
                self.engine.record_expiry(asset, kind)
                return
            self.cash -= amount
            self.quantities[asset] += bought
            self.filled_trades += 1
            self.engine.record_fill(asset, "buy", open_price / UNIT, self.step, kind)
        else:
            if amount == 0: return
            self.quantities[asset] -= amount
            self.cash += net_of_fee(units_value(amount, open_price))
            self.filled_trades += 1
            self.engine.record_fill(asset, "sell", open_price / UNIT, self.step,
                                    None, closed=self.quantities[asset] == 0)

    def build_features(self, asset, open_price, close_price):
        logs = self.log_hist[asset]
        returns = self.return_hist[asset]
        last = len(logs) - 1

        def lookback(span):
            return logs[last] - logs[last - span] if last >= span else None

        volatility = None
        efficiency = None
        if last >= 48:
            window = returns[last - 47:last + 1]
            mean = math.fsum(window) / 48.0
            variance = math.fsum(x * x for x in window) / 48.0 - mean * mean
            volatility = math.sqrt(variance) if variance > 0 else 1e-5
            path = math.fsum(abs(x) for x in window)
            efficiency = abs(lookback(48)) / path if path > 0 else None
        r48, r8 = lookback(48), lookback(8)
        strength = z48 = z8 = None
        if volatility:
            strength = (self.ema_fast[asset] / self.ema_slow[asset] - 1.0) / (volatility * ROOT24)
            if r48 is not None: z48 = r48 / (volatility * ROOT48)
            if r8 is not None: z8 = r8 / (volatility * ROOT8)
        high48 = max(self.close_hist[asset][last - 47:last + 1]) if last >= 47 else 0
        off_high = math.log(float(close_price) / high48) if high48 > 0 else None
        return {"close": close_price / UNIT, "open": open_price / UNIT,
                "r1": returns[last] if last >= 1 else 0.0,
                "r4": lookback(4), "r8": r8, "r24": lookback(24), "r48": r48,
                "r96": lookback(96), "vol48": volatility, "er48": efficiency,
                "ts": strength, "z48": z48, "z8": z8, "dd_high": off_high,
                "ema_up": self.ema_fast[asset] > self.ema_slow[asset]}

    def handle_candle(self, asset, t, o, h, l, c):
        if self.current_t is None or t != self.current_t:
            if self.current_t is not None:
                # the finished step's closing equity feeds the brakes
                self.engine.note_step_equity(self.last_equity / UNIT)
            self.current_t = t
            self.step += 1
        self.settle_pending(asset, o)
        close_f = float(c)
        if self.close_hist[asset]:
            self.return_hist[asset].append(math.log(close_f / self.close_hist[asset][-1]))
        else:
            self.return_hist[asset].append(0.0)
        self.close_hist[asset].append(close_f)
        self.log_hist[asset].append(math.log(close_f))
        if self.ema_fast[asset] is None:
            self.ema_fast[asset] = self.ema_slow[asset] = close_f
        else:
            self.ema_fast[asset] += self.alpha_fast * (close_f - self.ema_fast[asset])
            self.ema_slow[asset] += self.alpha_slow * (close_f - self.ema_slow[asset])
        self.latest_close[asset] = c
        snapshot = self.build_features(asset, o, c)
        self.features[asset] = snapshot
        equity = self.total_equity()
        self.last_equity = equity
        invested = sum(units_value(self.quantities[a], self.latest_close[a])
                       for a in ASSETS if a in self.latest_close and self.quantities[a])
        pending_spend = sum(order[1] for order in self.pending.values() if order and order[0] == "buy")
        cash_pct = int((self.cash - pending_spend) * 100 // equity) if equity > 0 else 0
        portfolio = {"step": self.step, "E": equity / UNIT, "cash_pct": cash_pct,
                     "invested_frac": invested / equity if equity > 0 else 0.0,
                     "pending_frac": pending_spend / equity if equity > 0 else 0.0,
                     "holding": {a: self.quantities[a] > 0 for a in ASSETS},
                     "trades": self.filled_trades}
        decision = self.engine.choose(asset, snapshot, self.features, portfolio)
        if decision[0] == "buy":
            spend = equity * decision[1] // 100
            if spend > self.cash - pending_spend or spend <= 0: return ("hold",)
            self.pending[asset] = ("buy", spend, self.step, decision[2])
            return ("buy", decision[1])
        if decision[0] == "sell":
            quantity = equity * decision[1] // 100 * UNIT // self.latest_close[asset]
            held = self.quantities[asset]
            if quantity >= held: quantity = held
            if quantity <= 0: return ("hold",)
            self.pending[asset] = ("sell", quantity, self.step, None)
            return ("sell", decision[1])
        return ("hold",)


def _digit_string(value):
    return isinstance(value, str) and value.isdigit() and 0 < len(value) <= 20


def read_candle(line):
    """Parse one line into (asset, t, open, high, low, close), or
    None when malformed; bad lines get a hold, keeping lockstep."""
    try: record = json.loads(line)
    except Exception: return None
    if not isinstance(record, dict): return None
    asset = record.get("asset")
    t = record.get("t")
    if asset not in ASSETS or not isinstance(t, int) or isinstance(t, bool): return None
    prices = []
    for field in ("open", "high", "low", "close"):
        value = record.get(field)
        if not _digit_string(value): return None
        prices.append(int(value))
    o, h, l, c = prices
    if o <= 0 or c <= 0: return None
    return asset, t, o, h, l, c


def main():
    bot = LedgerBot()
    out = sys.stdout
    for line in sys.stdin:
        candle = read_candle(line) if line.strip() else None
        if candle is None:
            out.write('{"action":"hold"}\n')
            out.flush()
            continue
        try: action = bot.handle_candle(*candle)
        except Exception: action = ("hold",)
        if action[0] == "hold":
            out.write('{"action":"hold"}\n')
        else:
            out.write(json.dumps({"action": action[0], "pct": int(action[1])},
                                 separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
