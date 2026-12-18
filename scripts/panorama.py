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
import math
import statistics
import sys
import time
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
    """返回 (读数, 理由列表),同时保留反转确认与衰竭信号的冲突。

    v3.2 判定输入白名单: price/h24/l24/e20_1h/e50_1h/vr1h/vr15/funding/k15/k1h(结构定方向)。
    OI×价格四态只是快照观察行(非开仓依据), 禁止进入本函数。
    """
    fb = []
    volume_reasons = []
    k15, k1h = d["k15"], d.get("k1h", [])
    # v3.1: 只扫近 6 根已完成K线(最后一根盘中未收盘,收盘前不作数),与量比口径一致
    for i in range(max(0, len(k15) - 7), len(k15) - 1):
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
        exhaustion_reasons.append("1h高潮量(量比 %.1f > 2.5)·时段相关·勿追(非转势)" % d["vr1h"])
    if (d["h24"] and d["price"] >= d["h24"] * 0.995
            and d["vr1h"] is not None and d["vr1h"] < 0.8):
        exhaustion_reasons.append("缩量逼近24h高(量价背离嫌疑)")
    if d["funding"] is not None and abs(d["funding"]) > 0.0005:
        exhaustion_reasons.append("费率极端(%.3f%%)·82天0触发·未检验" % (d["funding"] * 100))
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
    """Gate 5m 未平仓量(张)及该数据点的时间戳(取序列末条, 语义同 v3.1)。"""
    series = fetch_oi_series(limit=2)
    if series:
        return series[-1][1], series[-1][0]
    return None, None


def fetch_oi_series(limit=30):
    """Gate 5m 未平仓量序列(升序): [(time, oi)], 供 v3.2 OI×价格 观察行使用。

    只作观察: 不进入 judge() 的三态判定(结构定方向, 情绪只描述状态)。
    """
    try:
        r = requests.get(
            "https://api.gateio.ws/api/v4/futures/usdt/contract_stats",
            params={"contract": CONTRACT, "interval": "5m", "limit": limit},
            timeout=10,
        )
        data = r.json()
        if isinstance(data, list):
            out = []
            for item in data:
                try:
                    out.append((int(item.get("time")), int(item.get("open_interest"))))
                except (TypeError, ValueError):
                    continue
            return sorted(out)
    except Exception:
        pass
    return []


# ---- v3.2 OI×价格 观察行(只记录·非开仓依据; 严禁进 judge() 三态判定) ----

_OBS_MISSING = {"label": "缺数", "oi_pct": None, "px_pct": None}
# (名称, 起点偏移, 终点偏移) 相对 T: W5 T-300→T; W25 T-1800→T-300; W90 T-7200→T-1800
_OBS_WINDOWS = (("5m", 300, 0), ("25m", 1800, 300), ("90m", 7200, 1800))


def _obs_state(oi_start, oi_end, px_start, px_end):
    """一段窗口: 任一轴 |Δ|≈0 记「持平」, 否则 增仓/减仓 × 上涨/下跌。"""
    try:
        oi0, oi1, p0, p1 = float(oi_start), float(oi_end), float(px_start), float(px_end)
    except (TypeError, ValueError, OverflowError):
        return dict(_OBS_MISSING)
    if not all(map(math.isfinite, (oi0, oi1, p0, p1))) or oi0 <= 0 or p0 <= 0:
        return dict(_OBS_MISSING)
    oi_pct = (oi1 / oi0 - 1.0) * 100.0
    px_pct = (p1 / p0 - 1.0) * 100.0
    if not math.isfinite(oi_pct) or not math.isfinite(px_pct):
        return dict(_OBS_MISSING)
    label = ("增仓" if oi_pct > 0 else "减仓") + ("上涨" if px_pct > 0 else "下跌")
    if abs(oi_pct) < 1e-6 or abs(px_pct) < 1e-6:
        label = "持平"
    return {"label": label, "oi_pct": round(oi_pct, 4), "px_pct": round(px_pct, 4)}


def oi_price_obs(oi_series, k5, now_ts=None):
    """OI×价格 四态观察(v3.2): 非嵌套分段增量 最近5m / 前25m / 前90m, 只记录不判定。

    oi_series: [(秒, oi)] 升序; k5: [(秒, close)] 升序(5m 已收盘桶)。
    桶键=桶起点秒(300s); T=最新已完成桶。端点: W5 T-300→T, W25 T-1800→T-300, W90 T-7200→T-1800。
    缺端点/初值≤0 → 缺数; 任一轴 Δ≈0 → 持平。
    """
    now_ts = int(now_ts if now_ts is not None else time.time())
    def unique_map(rows):
        values = {}
        duplicates = set()
        for row in rows or []:
            try:
                t, value = row
                t = int(t)
            except (TypeError, ValueError, OverflowError):
                continue
            if t in values or t in duplicates:
                duplicates.add(t)
                values.pop(t, None)
                continue
            try:
                value = float(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(value):
                values[t] = value
            else:
                duplicates.add(t)
        return values

    oi_map = unique_map(oi_series)
    px_map = unique_map(k5)
    oi_times = set()
    for row in oi_series or []:
        try:
            oi_times.add(int(row[0]))
        except (TypeError, ValueError, OverflowError, IndexError):
            continue
    done = sorted(t for t in oi_times if t % 300 == 0 and t + 300 <= now_ts)
    out: dict = {name: dict(_OBS_MISSING) for name, _, _ in _OBS_WINDOWS}
    out["note"] = "非开仓依据"
    if not done:
        return out
    T = done[-1]
    for name, start_off, end_off in _OBS_WINDOWS:
        start_t, end_t = T - start_off, T - end_off
        if end_t in oi_map and start_t in oi_map and end_t in px_map and start_t in px_map:
            out[name] = _obs_state(oi_map[start_t], oi_map[end_t], px_map[start_t], px_map[end_t])
    return out


def oi_price_obs_line(obs):
    """快照文本观察行(v3.2): 追加末行, 原 9 行不动。"""
    parts = []
    for key, label in (("5m", "5m"), ("25m", "前25m"), ("90m", "前90m")):
        w = (obs or {}).get(key) or _OBS_MISSING
        if w.get("oi_pct") is None:
            parts.append("%s 缺数(NA/NA)" % label)
        else:
            parts.append("%s %s(OI%+.2f%%/价%+.2f%%)" % (label, w["label"], w["oi_pct"], w["px_pct"]))
    return "观察: OI×价格四态(非开仓依据) | " + " | ".join(parts)


def oi_chg_vs_history(oi, oi_ts=None, history=None, *, audit=None):
    history = HIST if history is None else history
    if oi is None or not history.exists():
        return None
    try:
        lines = [ln for ln in history.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if lines:
            prev = json.loads(lines[-1])
            prior = prev.get('oi_ts')
            if not all(type(x) is int and x > 0 and x % 300 == 0 for x in (prior, oi_ts)):
                return 'gap'
            if audit is not None:
                audit['oi_gap_seconds'] = oi_ts - prior
            if prior == oi_ts:
                return "stale"
            if oi_ts - prior != 300:
                return 'gap'
            if prev.get("oi") and prev['oi'] > 0 and oi > 0:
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
    k5 = ex.fetch_ohlcv(SYM, "5m", limit=30)
    fr = ex.fetch_funding_rate(SYM)
    funding = fr.get("fundingRate")

    price = tick["last"]
    vr1h, vr15 = vol_ratio(k1h), vol_ratio(k15)
    line1h, e20, e50 = trend_line(k1h, "1h")
    line15, _, _ = trend_line(k15, "15m")
    bg4h = background4h(k4h)
    h24 = max(k[2] for k in k1h[-24:])
    l24 = min(k[3] for k in k1h[-24:])
    oi_series = fetch_oi_series(limit=30)
    oi, oi_ts = (oi_series[-1][1], oi_series[-1][0]) if oi_series else (None, None)
    oi_audit = {'oi_gap_seconds': None}
    oi_chg = oi_chg_vs_history(oi, oi_ts, audit=oi_audit)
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
    elif oi_chg == 'gap':
        oi_part += ' 不可比'
    elif oi_chg is not None:
        oi_part += f"(环比 {oi_chg:+.2f}%)"
    oi_part += " (5m)"
    vr_part = (
        f"量比: 1h x{vr1h:.2f} | 15m x{vr15:.2f}" if vr1h and vr15 else "量比: 数据不足"
    )
    ups = [(v, n) for v, n in ((h24, "24h高"), (e50, "E50"), (e20, "E20")) if v and v >= price]
    downs = [(v, n) for v, n in ((l24, "24h低"), (e50, "E50"), (e20, "E20")) if v and v < price]
    key_line = ("关键位: 上 " + " / ".join(f"{v:,.0f}({n})" for v, n in sorted(ups))
                + " | 下 " + " / ".join(f"{v:,.0f}({n})" for v, n in sorted(downs, reverse=True)))
    obs = oi_price_obs(oi_series, [(int(k[0] // 1000), k[4]) for k in k5], now_ts=int(now.timestamp()))
    obs_line = oi_price_obs_line(obs)
    lines = [
        f"快照 {now:%Y-%m-%d %H:%M} CST",
        f"价格 {price:,.0f} | 24h 高 {h24:,.0f} / 低 {l24:,.0f}",
        f"{line1h} | {line15}",
        f"背景: 4h {bg4h[2:]}",
        vr_part,
        f"funding {funding * 100:+.4f}%{oi_part}",
        key_line,
        f"初筛: {'; '.join(flags) if flags else '无异常'}",
        f"判定: {reading} | {'; '.join(reasons)}",
        obs_line,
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
        **oi_audit,
        "bg4h": bg4h,
        "ema20_1h": e20,
        "ema50_1h": e50,
        "high_24h": h24,
        "low_24h": l24,
        "flags": flags,
        "oi_price_obs": obs,
    }
    HIST.parent.mkdir(parents=True, exist_ok=True)
    with open(HIST, "a", encoding="utf-8") as f:
        f.write(json.dumps(snap, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
