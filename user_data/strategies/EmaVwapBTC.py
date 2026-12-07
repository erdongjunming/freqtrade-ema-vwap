"""
EmaVwapBTC - Long/Short BTC-perp strategy for tiny wallets (7 USDT, 20x max leverage).

Adapted from EmaVwapLong (xenoxavier/freqtrade-ema-vwap) for:
  - BTC/USDT:USDT only (no diversification - signals must be high quality)
  - can_short = True (symmetric EMA9 x VWAP crossover both directions)
  - ADX > 20 regime filter (avoid chop / false breakouts)
  - ATR-adaptive stop, capped at 3.5% (20x liquidation ~4%)
  - 1:2 R:R (target = 2x stop distance)
  - MaxDrawdown 30% circuit breaker

Key BTC reality: min order ~0.001 BTC (~60 USDT notional) -> ~3 USDT margin per
trade at 20x. 7 USDT wallet = 2 bullets. Every entry must be a good one.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import numpy as np
import pandas as pd
from pandas import DataFrame

import talib.abstract as ta
from freqtrade.strategy import IStrategy, stoploss_from_absolute

logger = logging.getLogger(__name__)

ARM_BARS = 3            # bars an armed setup waits for breakout
MAX_STOP_PCT = 3.5      # must be inside 20x liquidation (~4%)
MAX_HOLD_HOURS = 60.0
DEFAULT_LEVERAGE = 20.0
LIQ_SAFETY = 0.80
ADX_MIN = 20.0          # regime filter: trend must be established


class EmaVwapBTC(IStrategy):
    INTERFACE_VERSION = 3

    can_short = True
    timeframe = "1h"

    minimal_roi = {"0": 10.0}
    stoploss = -0.99
    use_custom_stoploss = True
    trailing_stop = False

    process_only_new_candles = False
    use_exit_signal = True
    exit_profit_only = False
    startup_candle_count = 50

    order_types = {
        "entry": "limit",
        "exit": "limit",
        "emergency_exit": "market",
        "stoploss": "market",
        "stoploss_on_exchange": True,
        "stoploss_on_exchange_interval": 60,
    }

    @property
    def protections(self):
        return [
            {"method": "CooldownPeriod", "stop_duration_candles": 3},
            {
                "method": "StoplossGuard",
                "lookback_period_candles": 24,
                "trade_limit": 2,
                "stop_duration_candles": 12,
                "only_per_pair": True,
            },
            {
                "method": "StoplossGuard",
                "lookback_period_candles": 6,
                "trade_limit": 4,
                "stop_duration_candles": 2,
                "only_per_pair": False,
            },
            {"method": "MaxDrawdown", "max_allowed_drawdown": 0.30},
        ]

    # ----------------------------------------------------------- indicators
    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        if len(dataframe) < 40:
            return dataframe

        dataframe["ema9"] = ta.EMA(dataframe["close"], timeperiod=9)

        # Daily-anchored VWAP (resets 00:00 UTC)
        typical_price = (dataframe["high"] + dataframe["low"] + dataframe["close"]) / 3.0
        pv = typical_price * dataframe["volume"]
        day_group = pd.to_datetime(dataframe["date"]).dt.floor("D")
        cum_pv = pv.groupby(day_group).cumsum()
        cum_vol = dataframe["volume"].groupby(day_group).cumsum()
        dataframe["vwap"] = np.where(cum_vol > 0, cum_pv / cum_vol, dataframe["close"])

        # ATR(14) exponential
        prev_close = dataframe["close"].shift(1)
        tr = np.maximum(
            dataframe["high"] - dataframe["low"],
            np.maximum(
                (dataframe["high"] - prev_close).abs(),
                (dataframe["low"] - prev_close).abs(),
            ),
        )
        dataframe["atr"] = tr.ewm(span=14, adjust=False).mean()

        # Regime filter
        dataframe["adx"] = ta.ADX(dataframe, timeperiod=14)

        # Cross detection (closed candles)
        ema_prev = dataframe["ema9"].shift(1)
        vwap_prev = dataframe["vwap"].shift(1)
        cross_above = (dataframe["ema9"] > dataframe["vwap"]) & (ema_prev <= vwap_prev)
        cross_below = (dataframe["ema9"] < dataframe["vwap"]) & (ema_prev >= vwap_prev)

        # Rule: cross candle must close beyond both EMA9 and VWAP
        long_candle = (dataframe["close"] > dataframe["ema9"]) & (dataframe["close"] > dataframe["vwap"])
        short_candle = (dataframe["close"] < dataframe["ema9"]) & (dataframe["close"] < dataframe["vwap"])
        valid_long = cross_above & long_candle
        valid_short = cross_below & short_candle

        # Setup geometry at cross; stop = 2*ATR capped at 3.5%
        l_trigger = np.where(valid_long, dataframe["high"], np.nan)
        s_trigger = np.where(valid_short, dataframe["low"], np.nan)
        atr_at_l = np.where(valid_long, dataframe["atr"], np.nan)
        atr_at_s = np.where(valid_short, dataframe["atr"], np.nan)

        l_stop = np.where(valid_long & (l_trigger > 0), (2.0 * atr_at_l / l_trigger) * 100.0, np.nan)
        s_stop = np.where(valid_short & (s_trigger > 0), (2.0 * atr_at_s / s_trigger) * 100.0, np.nan)
        l_target = l_stop * 2.0
        s_target = s_stop * 2.0

        l_tradeable = valid_long & (l_stop < MAX_STOP_PCT)
        s_tradeable = valid_short & (s_stop < MAX_STOP_PCT)

        dataframe["is_cross_l"] = valid_long
        dataframe["is_cross_s"] = valid_short
        dataframe["l_trigger"] = l_trigger
        dataframe["s_trigger"] = s_trigger
        dataframe["l_stop_pct"] = l_stop
        dataframe["s_stop_pct"] = s_stop
        dataframe["l_target_pct"] = l_target
        dataframe["s_target_pct"] = s_target
        dataframe["l_tradeable"] = l_tradeable
        dataframe["s_tradeable"] = s_tradeable

        # Arm only the next ARM_BARS candles; consume a setup on its first signal.
        n = len(dataframe)
        ema_v = dataframe["ema9"].values
        vwap_v = dataframe["vwap"].values
        close_v = dataframe["close"].values
        adx_v = dataframe["adx"].values
        l_tr_v = l_tradeable.values
        s_tr_v = s_tradeable.values
        l_tg_v = l_trigger
        s_tg_v = s_trigger
        l_sp_v = l_stop
        s_sp_v = s_stop
        l_tp_v = l_target
        s_tp_v = s_target

        armed_l = np.zeros(n, dtype=bool)
        armed_s = np.zeros(n, dtype=bool)
        consumed_l = np.zeros(n, dtype=bool)
        consumed_s = np.zeros(n, dtype=bool)
        arm_l_trig = np.full(n, np.nan)
        arm_s_trig = np.full(n, np.nan)
        arm_l_stop = np.full(n, np.nan)
        arm_s_stop = np.full(n, np.nan)
        arm_l_tgt = np.full(n, np.nan)
        arm_s_tgt = np.full(n, np.nan)

        for i in range(n):
            for off in range(1, ARM_BARS + 1):
                ci = i - off
                if ci < 0:
                    break
                if l_tr_v[ci] and not consumed_l[ci]:
                    if all(ema_v[j] > vwap_v[j] for j in range(ci + 1, i + 1)):
                        armed_l[i] = True
                        arm_l_trig[i] = l_tg_v[ci]
                        arm_l_stop[i] = l_sp_v[ci]
                        arm_l_tgt[i] = l_tp_v[ci]
                        if close_v[i] > l_tg_v[ci] and adx_v[i] >= ADX_MIN:
                            consumed_l[ci] = True
                        break
                if s_tr_v[ci] and not consumed_s[ci]:
                    if all(ema_v[j] < vwap_v[j] for j in range(ci + 1, i + 1)):
                        armed_s[i] = True
                        arm_s_trig[i] = s_tg_v[ci]
                        arm_s_stop[i] = s_sp_v[ci]
                        arm_s_tgt[i] = s_tp_v[ci]
                        if close_v[i] < s_tg_v[ci] and adx_v[i] >= ADX_MIN:
                            consumed_s[ci] = True
                        break

        dataframe["armed_l"] = armed_l
        dataframe["armed_s"] = armed_s
        dataframe["arm_l_trig"] = arm_l_trig
        dataframe["arm_s_trig"] = arm_s_trig
        dataframe["arm_l_stop"] = arm_l_stop
        dataframe["arm_s_stop"] = arm_s_stop
        dataframe["arm_l_tgt"] = arm_l_tgt
        dataframe["arm_s_tgt"] = arm_s_tgt

        return dataframe

    # ----------------------------------------------------------- entries
    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe["enter_long"] = 0
        dataframe["enter_short"] = 0
        dataframe["enter_tag"] = ""

        regime = dataframe["adx"] >= ADX_MIN

        long_sig = (
            regime
            & dataframe["armed_l"]
            & (dataframe["close"] > dataframe["arm_l_trig"])
            & (dataframe["arm_l_stop"] < MAX_STOP_PCT)
        )
        short_sig = (
            regime
            & dataframe["armed_s"]
            & (dataframe["close"] < dataframe["arm_s_trig"])
            & (dataframe["arm_s_stop"] < MAX_STOP_PCT)
        )

        dataframe.loc[long_sig, "enter_long"] = 1
        dataframe.loc[short_sig, "enter_short"] = 1

        for idx in dataframe[long_sig].index:
            dataframe.loc[idx, "enter_tag"] = (
                f"btc_l_s{dataframe.loc[idx, 'arm_l_stop']:.2f}_t{dataframe.loc[idx, 'arm_l_tgt']:.2f}"
            )
        for idx in dataframe[short_sig].index:
            dataframe.loc[idx, "enter_tag"] = (
                f"btc_s_s{dataframe.loc[idx, 'arm_s_stop']:.2f}_t{dataframe.loc[idx, 'arm_s_tgt']:.2f}"
            )
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe["exit_long"] = 0
        dataframe["exit_short"] = 0
        return dataframe

    # ----------------------------------------------------------- stoploss
    def custom_stoploss(self, pair, trade, current_time, current_rate,
                        current_profit, after_fill, **kwargs) -> float:
        stop_pct = self._parse_tag(trade.enter_tag, "s", fallback=2.0)
        entry_rate = trade.open_rate or current_rate

        if trade.is_short:
            stop_price = entry_rate * (1.0 + stop_pct / 100.0)
            liq = getattr(trade, "liquidation_price", None)
            if liq and liq > entry_rate:
                safe = entry_rate + (liq - entry_rate) * LIQ_SAFETY
                stop_price = min(stop_price, safe)
        else:
            stop_price = entry_rate * (1.0 - stop_pct / 100.0)
            liq = getattr(trade, "liquidation_price", None)
            if liq and liq < entry_rate:
                safe = entry_rate - (entry_rate - liq) * LIQ_SAFETY
                stop_price = max(stop_price, safe)

        ratio = stoploss_from_absolute(
            stop_price, current_rate, is_short=trade.is_short,
            leverage=trade.leverage or DEFAULT_LEVERAGE,
        )
        return ratio if ratio is not None else -0.99

    # ----------------------------------------------------------- exits
    def custom_exit(self, pair, trade, current_time, current_rate,
                    current_profit, **kwargs) -> Optional[str]:
        entry_rate = trade.open_rate or current_rate
        target_pct = self._parse_tag(trade.enter_tag, "t", fallback=4.0)

        if trade.is_short:
            target_price = entry_rate * (1.0 - target_pct / 100.0)
            if current_rate <= target_price:
                return "target_hit_short"
        else:
            target_price = entry_rate * (1.0 + target_pct / 100.0)
            if current_rate >= target_price:
                return "target_hit_long"

        trade_open_date = trade.open_date_utc
        if trade_open_date:
            if current_time.tzinfo is None:
                current_time = current_time.replace(tzinfo=timezone.utc)
            if trade_open_date.tzinfo is None:
                trade_open_date = trade_open_date.replace(tzinfo=timezone.utc)
            if current_time - trade_open_date >= timedelta(hours=MAX_HOLD_HOURS):
                return "time_expired_60h"
        return None

    # ----------------------------------------------------------- leverage
    def leverage(self, pair, current_time, current_rate, proposed_leverage,
                 max_leverage, entry_tag, side, **kwargs) -> float:
        return min(DEFAULT_LEVERAGE, max_leverage)

    @staticmethod
    def _parse_tag(tag, key, fallback):
        if not tag:
            return fallback
        for part in tag.split("_"):
            if part.startswith(key):
                try:
                    return float(part[len(key):])
                except ValueError:
                    pass
        return fallback
