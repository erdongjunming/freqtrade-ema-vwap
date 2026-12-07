#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""BTC 盘面快照 —— 喊单与定时巡盘共用的数据底座。

拉 Gate USDT 永续(BTC_USDT)实时数据,计算趋势/量比/费率/OI/关键位,
输出紧凑结构化文本;每次运行把快照追加到 user_data/panorama_history.jsonl。
输出规则初筛与三态判断(延续/衰竭警告/反转确认),供 agent 复核。

用法: .venv/Scripts/python.exe scripts/panorama.py
"""
import io
import json
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

import ccxt
import requests

BASE = Path(__file__).resolve().parent.parent
HIST = BASE / "user_data" / "panorama_history.jsonl"
SYM = "BTC/USDT:USDT"
CONTRACT = "BTC_USDT"
CST = timezone(timedelta(hours=8))


def ema(closes, n):
    if len(closes) < n:
        return None
    k = 2.0 / (n + 1)
    e = sum(closes[:n]) / n
    for c in closes[n:]:
        e = c * k + e * (1 - k)
    return e


def vol_ratio(klines, n=20):
    """最近一根已完成K线的量 / 其前 n 根成交量中位数。最后一根通常未完成,跳过。"""
    if len(klines) < n + 2:
        return None
    base = statistics.median(k[5] for k in klines[-(n + 2):-2])
    return klines[-2][5] / base if base else None


def judge(d):
    """返回 (读数, 理由列表),同时保留反转确认与衰竭信号的冲突。"""
    fb = []
    volume_reasons = []
    k15, k1h = d["k15"], d.get("k1h", [])
    for i in range(max(0, len(k15) - 6), len(k15)):
        k = k15[i]
        before = [hour for hour in k1h if hour[0] < k[0]][-24:]
        if len(before) < 24:
            continue
        h24_before = max(hour[2] for hour in before)
        l24_before = min(hour[3] for hour in before)
        h, l, c = k[2], k[3], k[4]
        event_reasons = []
        if h > h24_before and c < h24_before:
            event_reasons.append("假突破24h高后收回")
        if l < l24_before and c > l24_before:
            event_reasons.append("假突破24h低后收回")
        fb.extend(event_reasons)
        if event_reasons and i >= 20:
            base = statistics.median(bar[5] for bar in k15[i - 20:i])
            event_vr = k[5] / base if base else None
            if event_vr is not None and event_vr > 1.5:
                volume_reasons.append("假突破伴随放量(15m量比 %.1f)" % event_vr)

    fbv = bool(volume_reasons)
    reversal_reasons = fb + volume_reasons

    exhaustion_reasons = []
    if d["vr1h"] is not None and d["vr1h"] > 2.5:
        exhaustion_reasons.append("1h高潮量(量比 %.1f > 2.5)" % d["vr1h"])
    if (d["h24"] and d["price"] >= d["h24"] * 0.995
            and d["vr1h"] is not None and d["vr1h"] < 0.8):
        exhaustion_reasons.append("缩量逼近24h高(量价背离嫌疑)")
    if d["funding"] is not None and abs(d["funding"]) > 0.0005:
        exhaustion_reasons.append("费率极端(%.3f%%)" % (d["funding"] * 100))
    if fb and not fbv:
        exhaustion_reasons.extend(fb + ["收回未放量,警惕反手"])

    if fbv and exhaustion_reasons:
        # 冲突态表示信号方向相反,默认不出手。
        return "冲突:反转确认+衰竭警告", reversal_reasons + exhaustion_reasons
    if fbv:
        return "反转确认", reversal_reasons
    if exhaustion_reasons:
        return "衰竭警告", exhaustion_reasons

    if d["e20_1h"] is not None and d["e50_1h"] is not None:
        if d["price"] > d["e20_1h"] > d["e50_1h"]:
            return "延续(多)", ["1h多头排列 C>E20>E50"]
        if d["price"] < d["e20_1h"] < d["e50_1h"]:
            return "延续(空)", ["1h空头排列 C<E20<E50"]

    return "垃圾时间", ["1h EMA纠缠,结构不清"]


def trend_line(klines, label):
    closes = [k[4] for k in klines]
    e20, e50 = ema(closes, 20), ema(closes, 50)
    if e20 is None or e50 is None:
        return f"{label}: 数据不足", None, None
    c = closes[-1]
    if c > e20 > e50:
        t = "多"
    elif c < e20 < e50:
        t = "空"
    else:
        t = "纠缠"
    return f"{label} {t}(C={c:,.0f} E20={e20:,.0f} E50={e50:,.0f})", e20, e50


def background4h(klines):
    closes = [k[4] for k in klines]
    e20, e50 = ema(closes, 20), ema(closes, 50)
    if e20 is None or e50 is None:
        return "4h数据不足"
    if closes[-1] > e20 > e50:
        return "4h多"
    if closes[-1] < e20 < e50:
        return "4h空"
    return "4h纠缠"


def fetch_oi():
    """Gate 5m 未平仓量(张)及该数据点的 API 时间戳。"""
    try:
        r = requests.get(
            "https://api.gateio.ws/api/v4/futures/usdt/contract_stats",
            params={"contract": CONTRACT, "interval": "5m", "limit": 2},
            timeout=10,
        )
        data = r.json()
        if isinstance(data, list) and data:
            return int(data[-1].get("open_interest", 0)), data[-1].get("time")
    except Exception:
        pass
    return None, None


def oi_chg_vs_history(oi, oi_ts=None, history=None):
    history = HIST if history is None else history
    if oi is None or not history.exists():
        return None
    try:
        lines = [ln for ln in history.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if lines:
            prev = json.loads(lines[-1])
            if oi_ts is not None and prev.get("oi_ts") == oi_ts:
                return "stale"
            if prev.get("oi"):
                return (oi - prev["oi"]) / prev["oi"] * 100.0
    except (OSError, ValueError, TypeError):
        pass
    return None


def main():
    ex = ccxt.gate({
        "options": {"defaultType": "swap"},
        "enableRateLimit": True,
        "timeout": 20000,  # 单次调用 20s 上限,防 cronjob 卡死
    })
    tick = ex.fetch_ticker(SYM)
    k1h = ex.fetch_ohlcv(SYM, "1h", limit=300)
    k15 = ex.fetch_ohlcv(SYM, "15m", limit=60)
    k4h = ex.fetch_ohlcv(SYM, "4h", limit=120)
    fr = ex.fetch_funding_rate(SYM)
    funding = fr.get("fundingRate")

    price = tick["last"]
    vr1h, vr15 = vol_ratio(k1h), vol_ratio(k15)
    line1h, e20, e50 = trend_line(k1h, "1h")
    line15, _, _ = trend_line(k15, "15m")
    bg4h = background4h(k4h)
    h24 = max(k[2] for k in k1h[-24:])
    l24 = min(k[3] for k in k1h[-24:])
    oi, oi_ts = fetch_oi()
    oi_chg = oi_chg_vs_history(oi, oi_ts)
    d = {
        "price": price, "h24": h24, "l24": l24,
        "e20_1h": e20, "e50_1h": e50,
        "vr1h": vr1h, "vr15": vr15, "funding": funding,
        "k15": k15, "k1h": k1h,
    }
    reading, reasons = judge(d)

    flags = []
    if vr1h and vr1h > 2.5:
        flags.append(f"1h异常放量(x{vr1h:.1f})")
    if funding is not None and abs(funding) > 0.0005:
        flags.append(f"费率极端({funding * 100:+.3f}%)")
    if isinstance(oi_chg, (int, float)) and abs(oi_chg) > 3:
        flags.append(f"OI剧变({oi_chg:+.1f}%)")
    if h24 > 0 and abs(price - h24) / price < 0.003:
        flags.append("逼近24h高")
    if l24 > 0 and abs(price - l24) / price < 0.003:
        flags.append("逼近24h低")

    now = datetime.now(CST)
    oi_part = f" | OI {oi / 1e8:.2f}亿张" if oi is not None else " | OI 不可用"
    if oi_chg == "stale":
        oi_part += " 未更新"
    elif oi_chg is not None:
        oi_part += f"(环比 {oi_chg:+.2f}%)"
    oi_part += " (5m)"
    vr_part = (
        f"量比: 1h x{vr1h:.2f} | 15m x{vr15:.2f}" if vr1h and vr15 else "量比: 数据不足"
    )
    lines = [
        f"快照 {now:%Y-%m-%d %H:%M} CST",
        f"价格 {price:,.0f} | 24h 高 {h24:,.0f} / 低 {l24:,.0f}",
        f"{line1h} | {line15}",
        f"背景: 4h {bg4h[2:]}",
        vr_part,
        f"funding {funding * 100:+.4f}%{oi_part}",
        f"关键位: 上 {h24:,.0f}(24h高)" + (f" / {e50:,.0f}(E50)" if e50 else "")
        + f" | 下 {l24:,.0f}(24h低)" + (f" / {e20:,.0f}(E20)" if e20 else ""),
        f"初筛: {'; '.join(flags) if flags else '无异常'}",
        f"判定: {reading} | {'; '.join(reasons)}",
    ]
    print("\n".join(lines))

    snap = {
        "ts": now.isoformat(),
        "price": price,
        "vol_ratio_1h": vr1h,
        "vol_ratio_15m": vr15,
        "funding": funding,
        "oi": oi,
        "oi_ts": oi_ts,
        "bg4h": bg4h,
        "ema20_1h": e20,
        "ema50_1h": e50,
        "high_24h": h24,
        "low_24h": l24,
        "flags": flags,
    }
    HIST.parent.mkdir(parents=True, exist_ok=True)
    with open(HIST, "a", encoding="utf-8") as f:
        f.write(json.dumps(snap, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
