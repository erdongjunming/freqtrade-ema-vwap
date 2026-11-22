#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""BTC 盘面快照 —— 喊单与定时巡盘共用的数据底座。

拉 Gate USDT 永续(BTC_USDT)实时数据,计算趋势/量比/费率/OI/关键位,
输出紧凑结构化文本;每次运行把快照追加到 user_data/panorama_history.jsonl。
只做数据与初筛,三态判断(延续/衰竭警告/反转确认)由 agent 完成。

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
    for k in d["k15"][-6:]:
        h, l, c = k[2], k[3], k[4]
        if h > d["h24"] and c < d["h24"]:
            fb.append("假突破24h高后收回")
        elif l < d["l24"] and c > d["l24"]:
            fb.append("假突破24h低后收回")

    fbv = bool(fb and d["vr15"] is not None and d["vr15"] > 1.5)
    reversal_reasons = fb + (["假突破伴随放量(15m量比 %.1f)" % d["vr15"]] if fbv else [])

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


def fetch_oi():
    """Gate 原生 contract_stats 拿未平仓量(张)。"""
    try:
        r = requests.get(
            "https://api.gateio.ws/api/v4/futures/usdt/contract_stats",
            params={"contract": CONTRACT, "interval": "1h", "limit": 2},
            timeout=10,
        )
        data = r.json()
        if isinstance(data, list) and data:
            return int(data[-1].get("open_interest", 0))
    except Exception:
        pass
    return None


def main():
    ex = ccxt.gate({
        "options": {"defaultType": "swap"},
        "enableRateLimit": True,
        "timeout": 20000,  # 单次调用 20s 上限,防 cronjob 卡死
    })
    tick = ex.fetch_ticker(SYM)
    k1h = ex.fetch_ohlcv(SYM, "1h", limit=60)
    k15 = ex.fetch_ohlcv(SYM, "15m", limit=60)
    fr = ex.fetch_funding_rate(SYM)
    funding = fr.get("fundingRate")

    price = tick["last"]
    vr1h, vr15 = vol_ratio(k1h), vol_ratio(k15)
    line1h, e20, e50 = trend_line(k1h, "1h")
    line15, _, _ = trend_line(k15, "15m")
    h24 = max(k[2] for k in k1h[-24:])
    l24 = min(k[3] for k in k1h[-24:])
    oi = fetch_oi()

    prev = None
    if HIST.exists():
        try:
            lines = [
                ln for ln in HIST.read_text(encoding="utf-8").strip().splitlines() if ln.strip()
            ]
            if lines:
                prev = json.loads(lines[-1])
        except Exception:
            pass

    oi_chg = None
    if oi and prev and prev.get("oi"):
        oi_chg = (oi - prev["oi"]) / prev["oi"] * 100.0

    flags = []
    if vr1h and vr1h > 2.5:
        flags.append(f"1h异常放量(x{vr1h:.1f})")
    if funding is not None and abs(funding) > 0.0005:
        flags.append(f"费率极端({funding * 100:+.3f}%)")
    if oi_chg is not None and abs(oi_chg) > 3:
        flags.append(f"OI剧变({oi_chg:+.1f}%)")
    if h24 > 0 and abs(price - h24) / price < 0.003:
        flags.append("逼近24h高")
    if l24 > 0 and abs(price - l24) / price < 0.003:
        flags.append("逼近24h低")

    now = datetime.now(CST)
    oi_part = (
        f" | OI {oi:,}张(环比 {oi_chg:+.2f}%)" if oi and oi_chg is not None
        else (f" | OI {oi:,}张" if oi else " | OI 不可用")
    )
    vr_part = (
        f"量比: 1h x{vr1h:.2f} | 15m x{vr15:.2f}" if vr1h and vr15 else "量比: 数据不足"
    )
    lines = [
        f"快照 {now:%Y-%m-%d %H:%M} CST",
        f"价格 {price:,.0f} | 24h 高 {h24:,.0f} / 低 {l24:,.0f}",
        f"{line1h} | {line15}",
        vr_part,
        f"funding {funding * 100:+.4f}%{oi_part}",
        f"关键位: 上 {h24:,.0f}(24h高)" + (f" / {e50:,.0f}(E50)" if e50 else "")
        + f" | 下 {l24:,.0f}(24h低)" + (f" / {e20:,.0f}(E20)" if e20 else ""),
        f"初筛: {'; '.join(flags) if flags else '无异常'}",
    ]
    print("\n".join(lines))

    snap = {
        "ts": now.isoformat(),
        "price": price,
        "vol_ratio_1h": vr1h,
        "vol_ratio_15m": vr15,
        "funding": funding,
        "oi": oi,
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
