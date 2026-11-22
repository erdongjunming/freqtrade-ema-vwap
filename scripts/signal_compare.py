#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Compare BTC 1h volume-ratio baselines and summarize current signal outcomes."""
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

from panorama import judge

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "user_data" / "data" / "gate" / "futures"
FILES = {
    "futures": DATA / "BTC_USDT_USDT-1h-futures.feather",
    "funding": DATA / "BTC_USDT_USDT-1h-funding_rate.feather",
    "mark": DATA / "BTC_USDT_USDT-1h-mark.feather",
}
SIGNALS = ["冲突:反转确认+衰竭警告", "反转确认", "衰竭警告", "延续(多)", "延续(空)", "垃圾时间"]


def volume_ratios(volumes, window, use_median):
    ratios = [None] * len(volumes)
    for i in range(window, len(volumes)):
        baseline = volumes[i - window:i]
        if not all(math.isfinite(value) for value in baseline + [volumes[i]]):
            continue
        center = statistics.median(baseline) if use_median else sum(baseline) / window
        if center:
            ratios[i] = volumes[i] / center
    return ratios


def ema_values(values, period):
    result = [None] * len(values)
    if len(values) < period:
        return result
    alpha = 2.0 / (period + 1)
    value = sum(values[:period]) / period
    result[period - 1] = value
    for i in range(period, len(values)):
        value = values[i] * alpha + value * (1 - alpha)
        result[i] = value
    return result


def value_or_none(value):
    return None if value is None or not math.isfinite(float(value)) else float(value)


def main():
    try:
        import pandas as pd
        import pyarrow.feather as feather
    except ImportError as exc:
        print("依赖不可用，未执行统计: %s" % exc)
        return

    missing = [str(path.relative_to(BASE)) for path in FILES.values() if not path.exists()]
    if missing:
        print("数据文件缺失: " + ", ".join(missing))
        return

    try:
        columns = {}
        print("Feather 列名（读取数据前确认）:")
        for name, path in FILES.items():
            columns[name] = feather.read_table(path, columns=[]).schema.names
            print("  %s: %s" % (path.name, ", ".join(columns[name])))

        required = {
            "futures": {"date", "high", "low", "close", "volume"},
            "funding": {"date", "funding_rate"},
            "mark": {"date", "close"},
        }
        for name, expected in required.items():
            absent = expected.difference(columns[name])
            if absent:
                print("列缺失，无法统计 %s: %s" % (name, ", ".join(sorted(absent))))
                return

        candles = pd.read_feather(FILES["futures"])
        funding = pd.read_feather(FILES["funding"])
        mark = pd.read_feather(FILES["mark"])
    except Exception as exc:
        print("数据读取失败，未执行统计: %s: %s" % (type(exc).__name__, exc))
        return

    for frame in (candles, funding, mark):
        frame["date"] = pd.to_datetime(frame["date"], utc=True)
    candles = candles.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
    funding = funding.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
    mark = mark.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)

    candles = candles.dropna(subset=["date", "high", "low", "close", "volume"]).reset_index(drop=True)
    funding = funding.dropna(subset=["date", "funding_rate"])
    mark_close = dict(zip(mark["date"], mark["close"].astype(float)))
    mark_dates = set(mark_close)
    mark_coverage = int(candles["date"].isin(mark_dates).sum())

    candles = pd.merge_asof(
        candles,
        funding[["date", "funding_rate"]],
        on="date",
        direction="backward",
    )
    count = len(candles)
    if count == 0:
        print("K 线数据为空，未执行统计")
        return

    volumes = candles["volume"].astype(float).tolist()
    closes = candles["close"].astype(float).tolist()
    dates = candles["date"]
    avg_ratios = volume_ratios(volumes, 20, use_median=False)
    median_ratios = volume_ratios(volumes, 20, use_median=True)

    print("\n1h 量比触发（当前 K 线量 / 前 20 根）:")
    for label, ratios in (("均量基线", avg_ratios), ("中位数基线", median_ratios)):
        hits = [i for i, ratio in enumerate(ratios) if ratio is not None and ratio > 2.5]
        hours = Counter(int(dates.iloc[i].hour) for i in hits)
        distribution = " ".join("%02d:%d" % (hour, hours[hour]) for hour in range(24))
        print("  %s: >2.5 %d 次" % (label, len(hits)))
        print("    UTC 小时分布: " + distribution)

    e20 = ema_values(closes, 20)
    e50 = ema_values(closes, 50)
    high24 = candles["high"].rolling(24, min_periods=1).max().tolist()
    low24 = candles["low"].rolling(24, min_periods=1).min().tolist()
    signal_indices = defaultdict(list)
    for i in range(count):
        reading, _ = judge({
            "price": closes[i],
            "h24": high24[i],
            "l24": low24[i],
            "e20_1h": e20[i],
            "e50_1h": e50[i],
            "vr1h": median_ratios[i],
            "vr15": None,
            "funding": value_or_none(candles["funding_rate"].iloc[i]),
            "k15": [],
        })
        signal_indices[reading].append(i)

    print("\n新规则信号次数（1h 历史数据）:")
    for signal in SIGNALS:
        print("  %s: %d" % (signal, len(signal_indices[signal])))
    print("  FB: 0, FBV: 0（无 15m 数据未计入）")

    print("\n信号触发后的 mark close 变化（百分比）:")
    for signal in SIGNALS:
        outcomes = []
        for horizon in (4, 8):
            changes = []
            for i in signal_indices[signal]:
                future = i + horizon
                start_close = mark_close.get(dates.iloc[i])
                future_close = mark_close.get(dates.iloc[future]) if future < count else None
                if start_close and future_close is not None:
                    changes.append((future_close / start_close - 1) * 100)
            if changes:
                mean = statistics.mean(changes)
                median = statistics.median(changes)
                outcomes.append("%dh n=%d 均值=%+.3f%% 中位数=%+.3f%%" % (
                    horizon, len(changes), mean, median,
                ))
            else:
                outcomes.append("%dh n=0 均值=-- 中位数=--" % horizon)
        print("  %s: %s" % (signal, " | ".join(outcomes)))

    print("\nmark 数据时间戳覆盖: %d/%d 根 1h K 线；信号由 futures K 线和 funding 判定，收益使用 mark close 计算" % (mark_coverage, count))
    print("样本起止日期（UTC）: %s 至 %s" % (
        dates.iloc[0].strftime("%Y-%m-%d %H:%M"),
        dates.iloc[-1].strftime("%Y-%m-%d %H:%M"),
    ))
    print("统计用途：sanity check；未搜索或优化任何阈值。")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
