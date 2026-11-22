#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""BTC 盘面 HTML 仪表盘生成器(实时版)。

数据: Gate BTC/USDT 永续。
输出: web/panorama.html —— 自包含页面骨架,双击即开。
实时层: 页面加载后由浏览器 JS 直连 Gate 公共 API(CORS 已实测放行):
      - 价格/24h高低: 5 秒刷新
      - 15m K线+成交量+EMA、当日 1m 分时图、量比/funding/OI、三态读数: 60 秒刷新
      - 零常驻进程、零代理,页面开着就活着。
规则引擎: JS 端与 python 端同判据,读数实时重算;
      与 Hermes agent 判读并行,不一致时以巡盘日志为准。

用法: .venv/Scripts/python.exe scripts/panorama_html.py
"""
import io
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

import ccxt
import requests

BASE = Path(__file__).resolve().parent.parent
WEB = BASE / "web"
HIST = BASE / "user_data" / "panorama_history.jsonl"
SYM = "BTC/USDT:USDT"
CONTRACT = "BTC_USDT"
CST = timezone(timedelta(hours=8))


# ---------- 数据层 (与 panorama.py 同口径, 只读 jsonl 不写) ----------

def ema(closes, n):
    if len(closes) < n:
        return [None] * len(closes)
    k = 2.0 / (n + 1)
    out = [None] * len(closes)
    e = sum(closes[:n]) / n
    out[n - 1] = e
    for i in range(n, len(closes)):
        e = closes[i] * k + e * (1 - k)
        out[i] = e
    return out


def vol_ratio(klines, n=20):
    """最近一根已完成K线的量 / 其前 n 根均量。klines 最后一根通常未完成,跳过。"""
    if len(klines) < n + 2:
        return None
    base = sum(k[5] for k in klines[-(n + 2):-2]) / n
    return klines[-2][5] / base if base else None


def fetch_oi():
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


def oi_chg_vs_history(oi):
    if not oi or not HIST.exists():
        return None
    try:
        lines = [ln for ln in HIST.read_text(encoding="utf-8").strip().splitlines() if ln.strip()]
        if lines:
            prev = json.loads(lines[-1])
            if prev.get("oi"):
                return (oi - prev["oi"]) / prev["oi"] * 100.0
    except Exception:
        pass
    return None


# ---------- 规则引擎 (判据与 巡盘日志.md 三态表一致) ----------

def judge(d):
    """返回 (读数, 理由列表)。优先级: 反转确认 > 衰竭警告 > 延续 > 垃圾时间。"""
    fb = []

    for k in d["k15"][-6:]:
        h, l, c = k[2], k[3], k[4]
        if h > d["h24"] and c < d["h24"]:
            fb.append("假突破24h高后收回")
        elif l < d["l24"] and c > d["l24"]:
            fb.append("假突破24h低后收回")

    if fb and d["vr15"] and d["vr15"] > 1.5:
        return "反转确认", fb + ["假突破伴随放量(15m量比 %.1f)" % d["vr15"]]

    warns = []
    if fb:
        warns += fb + ["收回未放量,警惕反手"]
    if d["vr1h"] and d["vr1h"] > 2.5:
        warns.append("1h高潮量(量比 %.1f > 2.5)" % d["vr1h"])
    if d["h24"] and d["price"] >= d["h24"] * 0.995 and d["vr1h"] is not None and d["vr1h"] < 0.8:
        warns.append("缩量逼近24h高(量价背离嫌疑)")
    if d["funding"] is not None and abs(d["funding"]) > 0.0005:
        warns.append("费率极端(%.3f%%)" % (d["funding"] * 100))
    if warns:
        return "衰竭警告", warns

    if d["e20_1h"] and d["e50_1h"]:
        if d["price"] > d["e20_1h"] > d["e50_1h"]:
            return "延续(多)", ["1h多头排列 C>E20>E50"]
        if d["price"] < d["e20_1h"] < d["e50_1h"]:
            return "延续(空)", ["1h空头排列 C<E20<E50"]

    return "垃圾时间", ["1h EMA纠缠,结构不清"]


# ---------- 渲染 ----------

HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BTC 盘面 · Gate 永续</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: #0d1117; color: #e6edf3; font-family: "Segoe UI", "Microsoft YaHei", sans-serif;
         padding: 18px 22px 26px; max-width: 1080px; margin: 0 auto; }
  .top { display: flex; justify-content: space-between; align-items: baseline; color: #8b949e; font-size: 13px; }
  .top .live { color: #3fb950; }
  .price-block { margin: 14px 0 6px; display: flex; align-items: baseline; gap: 14px; flex-wrap: wrap; }
  .price { font-size: 42px; font-weight: 700; letter-spacing: 0.5px; }
  .chg-up { color: #3fb950; font-size: 18px; font-weight: 600; }
  .chg-down { color: #f85149; font-size: 18px; font-weight: 600; }
  .reading { display: inline-block; padding: 8px 18px; border-radius: 8px; font-size: 20px; font-weight: 700; margin: 8px 0 4px; }
  .r-continue { background: rgba(63,185,80,0.16); color: #3fb950; border: 1px solid rgba(63,185,80,0.5); }
  .r-warn { background: rgba(240,136,62,0.16); color: #f0883e; border: 1px solid rgba(240,136,62,0.5); }
  .r-reverse { background: rgba(248,81,73,0.16); color: #f85149; border: 1px solid rgba(248,81,73,0.5); }
  .r-idle { background: rgba(139,148,158,0.14); color: #8b949e; border: 1px solid rgba(139,148,158,0.4); }
  .reasons { color: #8b949e; font-size: 13px; margin: 2px 0 14px; }
  .cards { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-bottom: 18px; }
  .card { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 10px 12px; }
  .card .label { color: #8b949e; font-size: 12px; margin-bottom: 4px; }
  .card .value { font-size: 19px; font-weight: 700; }
  .card.vol .value { font-size: 24px; }
  .card.vol { border-color: rgba(240,185,11,0.45); }
  .hot { color: #f0883e; }
  .agent-box { background: #161b22; border: 1px solid rgba(126,87,194,0.45); border-radius: 8px; padding: 12px 14px; margin-bottom: 16px; }
  .agent-box .a-head { color: #a78bfa; font-size: 13px; font-weight: 700; margin-bottom: 8px; display: flex; justify-content: space-between; }
  .agent-box .a-head .a-src { color: #8b949e; font-weight: 400; font-size: 12px; }
  .agent-box .a-line { color: #8b949e; font-size: 13px; margin-top: 6px; }
  .agent-box .a-line.a-advice { color: #c9d1d9; }
  .section-title { color: #8b949e; font-size: 13px; margin: 16px 0 6px; }
  #chart, #intraday { width: 100%; }
  .foot { margin-top: 14px; color: #6e7681; font-size: 12px; }
  @media (max-width: 720px) { .cards { grid-template-columns: repeat(2, 1fr); } .price { font-size: 32px; } }
</style>
</head>
<body>
  <div class="top"><span>BTC/USDT 永续 · Gate 数据源 · <span class="live">LIVE</span></span><span>更新 <span id="p-ts">__TS__</span></span></div>
  <div class="price-block">
    <div class="price" id="p-price">__PRICE__</div>
    <div class="__CHG_CLASS__" id="p-chg">24h __CHG__</div>
  </div>
  <div class="reading __READING_CLASS__" id="r-reading">__READING__</div>
  <div class="reasons" id="r-reasons">__REASONS__</div>
  <div class="agent-box">
    <div class="a-head">Agent 分析 <span class="a-src" id="a-src">--</span></div>
    <div class="reading r-idle" id="a-reading">等待分析</div>
    <div class="a-line" id="a-reasons">--</div>
    <div class="a-line a-advice" id="a-advice">--</div>
  </div>
  <div class="cards">
    <div class="card vol"><div class="label">量比 1h(成交量核心)</div><div class="value __VR1H_CLASS__" id="c-vr1h">__VR1H__</div></div>
    <div class="card vol"><div class="label">量比 15m</div><div class="value __VR15_CLASS__" id="c-vr15">__VR15__</div></div>
    <div class="card"><div class="label">资金费率</div><div class="value" id="c-fund">__FUND__</div></div>
    <div class="card"><div class="label">持仓 OI</div><div class="value" id="c-oi">__OI__</div></div>
    <div class="card"><div class="label">24h 高</div><div class="value" id="c-h24">__H24__</div></div>
    <div class="card"><div class="label">24h 低</div><div class="value" id="c-l24">__L24__</div></div>
    <div class="card"><div class="label">1h EMA20</div><div class="value" id="c-e20">__E20__</div></div>
    <div class="card"><div class="label">1h EMA50</div><div class="value" id="c-e50">__E50__</div></div>
  </div>
  <div class="section-title">分时走势 · 当日 1m · 黄=价格线 蓝=均价线(VWAP) · 底部=成交量柱(绿涨红跌) · 基准=当日0点开盘</div>
  <div id="intraday"></div>
  <div class="section-title">15m K线 · 黄=EMA20 蓝=EMA50 · 底部为成交量柱(绿涨红跌)</div>
  <div id="chart"></div>
  <div class="foot">价格+分时 3s 刷新 / 15m K线与指标 60s 刷新 · 实时读数与 Hermes 判读并行,不一致以巡盘日志为准 · 数据: Gate 公共 API,浏览器直连</div>
<script src="lightweight-charts.standalone.production.js"></script>
<script>__AGENT_JS__</script>
<script>
const DATA = __DATA__;
const UP = 'rgba(63,185,80,0.45)', DOWN = 'rgba(248,81,73,0.45)';
const el = (id) => document.getElementById(id);
const fmtN = (x, d) => (x === null || x === undefined || isNaN(x)) ? '--' : Number(x).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });

function makeChart(id, height, extra) {
  const base = {
    height: height,
    layout: { background: { type: 'solid', color: '#0d1117' }, textColor: '#8b949e' },
    grid: { vertLines: { color: 'rgba(48,54,61,0.35)' }, horzLines: { color: 'rgba(48,54,61,0.35)' } },
    timeScale: { timeVisible: true, secondsVisible: false, borderColor: '#30363d' },
    rightPriceScale: { borderColor: '#30363d' },
    crosshair: { mode: 0 },
  };
  return LightweightCharts.createChart(el(id), Object.assign(base, extra || {}));
}

function emaArr(closes, n) {
  if (closes.length < n) return [];
  const k = 2 / (n + 1), out = [];
  let e = 0;
  for (let i = 0; i < n; i++) e += closes[i];
  e /= n;
  out.push(e);
  for (let i = n; i < closes.length; i++) { e = closes[i] * k + e * (1 - k); out.push(e); }
  return out;
}

// Gate futures candlesticks 实测返回对象数组: {t:秒, o, h, l, c, v:张, sum}
// 归一化为内部格式 [t毫秒, open, high, low, close, volume]
const normK = (raw) => raw.map((k) => [k.t * 1000, Number(k.o), Number(k.h), Number(k.l), Number(k.c), Number(k.v)]);

// ---- 15m K线图 ----
const chart15 = makeChart('chart', 460);
const candleS = chart15.addSeries(LightweightCharts.CandlestickSeries, { upColor: '#26a69a', downColor: '#ef5350', borderVisible: false, wickUpColor: '#26a69a', wickDownColor: '#ef5350' });
const e20S = chart15.addSeries(LightweightCharts.LineSeries, { color: '#f0b90b', lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
const e50S = chart15.addSeries(LightweightCharts.LineSeries, { color: '#4ea1ff', lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
const volS = chart15.addSeries(LightweightCharts.HistogramSeries, { priceFormat: { type: 'volume' }, priceScaleId: 'vol', lastValueVisible: false, priceLineVisible: false });
volS.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });

function paint15(klines, fit) {
  const candles = [], volume = [], closes = [];
  for (const k of klines) {
    const t = k[0] / 1000;
    candles.push({ time: t, open: k[1], high: k[2], low: k[3], close: k[4] });
    volume.push({ time: t, value: k[5], color: k[4] >= k[1] ? UP : DOWN });
    closes.push(k[4]);
  }
  candleS.setData(candles);
  volS.setData(volume);
  const e20 = emaArr(closes, 20), e50 = emaArr(closes, 50);
  e20S.setData(e20.map((v, i) => ({ time: klines[i + 19][0] / 1000, value: v })));
  e50S.setData(e50.map((v, i) => ({ time: klines[i + 49][0] / 1000, value: v })));
  if (fit) chart15.timeScale().fitContent();
}
paint15(DATA.klines15, true);

// ---- 15m 增量状态与更新(避免全量重绘黑屏) ----
const s15 = { lastT: 0, e20: null, e50: null };
function initS15(klines) {
  const closes = klines.map((k) => k[4]);
  const e20a = emaArr(closes, 20), e50a = emaArr(closes, 50);
  s15.lastT = klines[klines.length - 1][0];
  s15.e20 = e20a.length >= 2 ? e20a[e20a.length - 2] : null;
  s15.e50 = e50a.length >= 2 ? e50a[e50a.length - 2] : null;
}
function paint15Inc(klines) {
  if (!klines || klines.length < 2) return;
  if (s15.lastT === 0 || s15.e20 === null || s15.e50 === null) {
    paint15(klines, true);
    initS15(klines);
    return;
  }
  const k20 = 2 / 21, k50 = 2 / 51;
  for (const bar of klines) {
    if (bar[0] < s15.lastT) continue;
    const t = bar[0] / 1000;
    candleS.update({ time: t, open: bar[1], high: bar[2], low: bar[3], close: bar[4] });
    volS.update({ time: t, value: bar[5], color: bar[4] >= bar[1] ? UP : DOWN });
    s15.e20 = bar[4] * k20 + s15.e20 * (1 - k20);
    s15.e50 = bar[4] * k50 + s15.e50 * (1 - k50);
    e20S.update({ time: t, value: s15.e20 });
    e50S.update({ time: t, value: s15.e50 });
  }
  s15.lastT = klines[klines.length - 1][0];
}
initS15(DATA.klines15);

// ---- 当日 1m 分时图 ----
const chartIntra = makeChart('intraday', 260);
const lineP = chartIntra.addSeries(LightweightCharts.LineSeries, { color: '#f0b90b', lineWidth: 2, priceLineVisible: false, lastValueVisible: false, priceFormat: { type: 'percent' } });
const lineA = chartIntra.addSeries(LightweightCharts.LineSeries, { color: '#4ea1ff', lineWidth: 1, priceLineVisible: false, lastValueVisible: false, priceFormat: { type: 'percent' } });
const volIntraS = chartIntra.addSeries(LightweightCharts.HistogramSeries, { priceFormat: { type: 'volume' }, priceScaleId: 'vol-intra', lastValueVisible: false, priceLineVisible: false });
volIntraS.priceScale().applyOptions({ scaleMargins: { top: 0.75, bottom: 0 } });
let intraFitted = false;

function paintIntra(klines1m) {
  if (!klines1m || klines1m.length < 2) return;
  const base = klines1m[0][1];
  const lp = [], la = [], vp = [];
  let cumPv = 0, cumV = 0;
  for (const k of klines1m) {
    const t = k[0] / 1000;
    lp.push({ time: t, value: k[4] / base - 1 });
    cumPv += k[4] * k[5];
    cumV += k[5];
    la.push({ time: t, value: (cumPv / cumV) / base - 1 });
    vp.push({ time: t, value: k[5], color: k[4] >= k[1] ? UP : DOWN });
  }
  lineP.setData(lp);
  lineA.setData(la);
  volIntraS.setData(vp);
  if (!intraFitted) { chartIntra.timeScale().fitContent(); intraFitted = true; }
}

// ---- 分时增量状态与更新(避免每 3 秒全量重绘黑屏) ----
let intraLastT = 0;
function paintIntraInc(klines1m) {
  if (!klines1m || klines1m.length < 2) return;
  if (intraLastT === 0) {
    paintIntra(klines1m);
    intraLastT = klines1m[klines1m.length - 1][0];
    return;
  }
  const base = klines1m[0][1];
  let cumPv = 0, cumV = 0;
  for (const k of klines1m) {
    if (k[0] < intraLastT) { cumPv += k[4] * k[5]; cumV += k[5]; continue; }
    const t = k[0] / 1000;
    lineP.update({ time: t, value: k[4] / base - 1 });
    cumPv += k[4] * k[5];
    cumV += k[5];
    lineA.update({ time: t, value: (cumPv / cumV) / base - 1 });
    volIntraS.update({ time: t, value: k[5], color: k[4] >= k[1] ? UP : DOWN });
  }
  intraLastT = klines1m[klines1m.length - 1][0];
}

// ---- 实时数据层 ----
const API = 'https://api.gateio.ws';
const g = (path) => fetch(API + path).then((r) => r.json());

function updIntra() {
  g('/api/v4/futures/usdt/tickers?contract=BTC_USDT').then((d) => {
    const t = d[0];
    el('p-price').textContent = fmtN(t.last, 0);
    const chg = t.change_percentage;
    const ce = el('p-chg');
    ce.textContent = '24h ' + (chg >= 0 ? '+' : '') + Number(chg).toFixed(2) + '%';
    ce.className = chg >= 0 ? 'chg-up' : 'chg-down';
    el('c-h24').textContent = fmtN(t.high_24h, 0);
    el('c-l24').textContent = fmtN(t.low_24h, 0);
  }).catch(() => {});
  g('/api/v4/futures/usdt/candlesticks?contract=BTC_USDT&interval=1m&limit=1440').then((d) => {
    const dayStart = Math.floor(Date.now() / 1000 / 86400) * 86400;
    paintIntraInc(normK(d.filter((k) => k.t >= dayStart)));
  }).catch(() => {});
}

function vrOf(klines) {
  if (!klines || klines.length < 22) return null;
  let s = 0;
  for (let i = klines.length - 22; i < klines.length - 2; i++) s += klines[i][5];
  const base = s / 20;
  const last = klines[klines.length - 2][5];
  return base > 0 ? last / base : null;
}

function judgeRT(d) {
  const fb = [];
  for (let i = Math.max(0, d.klines15.length - 6); i < d.klines15.length; i++) {
    const k = d.klines15[i];
    if (k[2] > d.h24 && k[4] < d.h24) fb.push('假突破24h高后收回');
    else if (k[3] < d.l24 && k[4] > d.l24) fb.push('假突破24h低后收回');
  }
  if (fb.length && d.vr15 && d.vr15 > 1.5) return ['反转确认', fb.concat(['假突破伴随放量(15m量比 ' + d.vr15.toFixed(1) + ')'])];
  const warns = [];
  if (fb.length) warns.push(fb.join('、') + ',收回未放量,警惕反手');
  if (d.vr1h && d.vr1h > 2.5) warns.push('1h高潮量(量比 ' + d.vr1h.toFixed(1) + ' > 2.5)');
  if (d.h24 && d.price >= d.h24 * 0.995 && d.vr1h !== null && d.vr1h < 0.8) warns.push('缩量逼近24h高(量价背离嫌疑)');
  if (d.funding !== null && Math.abs(d.funding) > 0.0005) warns.push('费率极端(' + (d.funding * 100).toFixed(3) + '%)');
  if (warns.length) return ['衰竭警告', warns];
  if (d.e20 && d.e50) {
    if (d.price > d.e20 && d.e20 > d.e50) return ['延续(多)', ['1h多头排列 C>E20>E50']];
    if (d.price < d.e20 && d.e20 < d.e50) return ['延续(空)', ['1h空头排列 C<E20<E50']];
  }
  return ['垃圾时间', ['1h EMA纠缠,结构不清']];
}

const READING_CLS = { '延续(多)': 'r-continue', '延续(空)': 'r-continue', '衰竭警告': 'r-warn', '反转确认': 'r-reverse', '垃圾时间': 'r-idle' };
let curOi = null;

function updAll() {
  const jobs = [
    g('/api/v4/futures/usdt/candlesticks?contract=BTC_USDT&interval=15m&limit=300'),
    g('/api/v4/futures/usdt/candlesticks?contract=BTC_USDT&interval=1h&limit=60'),
    g('/api/v4/futures/usdt/contracts/BTC_USDT'),
    g('/api/v4/futures/usdt/contract_stats?contract=BTC_USDT&interval=1h&limit=2'),
  ];
  Promise.all(jobs).then((rs) => {
    const k15 = normK(rs[0]), k1h = normK(rs[1]), contract = rs[2], stats = rs[3];
    if (!Array.isArray(k15) || !k15.length) return;
    paint15Inc(k15);
    const vr1h = vrOf(k1h), vr15 = vrOf(k15);
    const funding = contract.funding_rate;
    let oi = null;
    if (Array.isArray(stats) && stats.length) oi = stats[stats.length - 1].open_interest;
    const oiPrev = curOi;
    curOi = oi;
    const closes1h = k1h.map((k) => k[4]);
    const e20a = emaArr(closes1h, 20), e50a = emaArr(closes1h, 50);
    const e20 = e20a.length ? e20a[e20a.length - 1] : null;
    const e50 = e50a.length ? e50a[e50a.length - 1] : null;
    const price = k15[k15.length - 1][4];
    const h24 = Math.max.apply(null, k1h.slice(-24).map((k) => k[2]));
    const l24 = Math.min.apply(null, k1h.slice(-24).map((k) => k[3]));
    const jd = judgeRT({ price: price, h24: h24, l24: l24, vr1h: vr1h, vr15: vr15, funding: funding, e20: e20, e50: e50, klines15: k15 });
    el('c-vr1h').textContent = vr1h === null ? '--' : 'x' + vr1h.toFixed(2);
    el('c-vr1h').className = 'value ' + (vr1h > 2.5 ? 'hot' : '');
    el('c-vr15').textContent = vr15 === null ? '--' : 'x' + vr15.toFixed(2);
    el('c-vr15').className = 'value ' + (vr15 > 2.5 ? 'hot' : '');
    el('c-fund').textContent = (funding === null || funding === undefined) ? '--' : (funding >= 0 ? '+' : '') + (funding * 100).toFixed(4) + '%';
    let oiTxt = oi ? (oi / 1e8).toFixed(2) + '亿张' : '--';
    if (oi && oiPrev) oiTxt += ' (' + ((oi - oiPrev) / oiPrev * 100).toFixed(2) + '%)';
    el('c-oi').textContent = oiTxt;
    el('c-e20').textContent = fmtN(e20, 0);
    el('c-e50').textContent = fmtN(e50, 0);
    const rd = el('r-reading');
    rd.textContent = jd[0];
    rd.className = 'reading ' + (READING_CLS[jd[0]] || 'r-idle');
    el('r-reasons').textContent = '判定(实时): ' + jd[1].join('; ');
    el('p-ts').textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });
  }).catch(() => {});
}

// ---- Agent 分析区(快照动态重载) ----
function renderAgent() {
  const a = window.AGENT_ANALYSIS;
  if (!a) return;
  const rd = el('a-reading');
  rd.textContent = a.reading || '--';
  rd.className = 'reading ' + (READING_CLS[a.reading] || 'r-idle');
  el('a-reasons').textContent = '理由: ' + (a.reasons || '--');
  el('a-advice').textContent = '操作: ' + (a.advice || '--');
  el('a-src').textContent = (a.ts || '--') + (a.source ? ' · ' + a.source : '');
}
function loadAnalysis() {
  const s = document.createElement('script');
  s.src = 'analysis.js?t=' + Date.now();
  s.onload = function() { renderAgent(); s.remove(); };
  s.onerror = function() { s.remove(); };
  document.head.appendChild(s);
}

updIntra();
updAll();
renderAgent();
setInterval(updIntra, 3000);
setInterval(updAll, 60000);
setInterval(loadAnalysis, 60000);
</script>
</body>
</html>
"""


def fmt_num(x, dec=0):
    if x is None:
        return "--"
    return ("{:,." + str(dec) + "f}").format(x)


def main():
    ex = ccxt.gate({"options": {"defaultType": "swap"}, "enableRateLimit": True, "timeout": 20000})
    tick = ex.fetch_ticker(SYM)
    k1h = ex.fetch_ohlcv(SYM, "1h", limit=60)
    k15 = ex.fetch_ohlcv(SYM, "15m", limit=300)
    fr = ex.fetch_funding_rate(SYM)
    funding = fr.get("fundingRate")

    price = tick["last"]
    chg = tick.get("percentage")
    if chg is None and len(k1h) >= 24:
        ref = k1h[-25][4] if len(k1h) >= 25 else k1h[0][1]
        chg = (price - ref) / ref * 100 if ref else None

    closes1h = [k[4] for k in k1h]
    e20_1h = ema(closes1h, 20)[-1] if len(closes1h) >= 20 else None
    e50_1h = ema(closes1h, 50)[-1] if len(closes1h) >= 50 else None
    vr1h = vol_ratio(k1h)
    vr15 = vol_ratio(k15)
    h24 = max(k[2] for k in k1h[-24:])
    l24 = min(k[3] for k in k1h[-24:])
    oi = fetch_oi()
    oi_chg = oi_chg_vs_history(oi)

    d = {
        "price": price, "h24": h24, "l24": l24,
        "e20_1h": e20_1h, "e50_1h": e50_1h,
        "vr1h": vr1h, "vr15": vr15,
        "funding": funding, "k15": k15,
    }
    reading, reasons = judge(d)

    data_js = json.dumps({"klines15": k15})

    agent_js = ""
    af = WEB / "analysis.js"
    if af.exists():
        try:
            agent_js = af.read_text(encoding="utf-8").strip()
        except Exception:
            agent_js = ""

    reading_cls = {"延续(多)": "r-continue", "延续(空)": "r-continue",
                   "衰竭警告": "r-warn", "反转确认": "r-reverse", "垃圾时间": "r-idle"}[reading]
    chg_cls = "chg-up" if (chg is not None and chg >= 0) else "chg-down"
    chg_txt = ("%+.2f%%" % (chg * 100)) if chg is not None else "--"
    oi_txt = ("%s亿张" % fmt_num(oi / 1e8, 2)) if oi else "--"
    oi_txt += (" (%.2f%%)" % oi_chg) if oi_chg is not None else ""

    vr1h_cls = "hot" if (vr1h is not None and vr1h > 2.5) else ""
    vr15_cls = "hot" if (vr15 is not None and vr15 > 2.5) else ""

    page = (HTML
            .replace("__TS__", datetime.now(CST).strftime("%Y-%m-%d %H:%M"))
            .replace("__PRICE__", fmt_num(price, 0))
            .replace("__CHG__", chg_txt)
            .replace("__CHG_CLASS__", chg_cls)
            .replace("__READING__", reading)
            .replace("__READING_CLASS__", reading_cls)
            .replace("__REASONS__", "判定: " + "; ".join(reasons))
            .replace("__VR1H__", ("x%.2f" % vr1h) if vr1h is not None else "--")
            .replace("__VR1H_CLASS__", vr1h_cls)
            .replace("__VR15__", ("x%.2f" % vr15) if vr15 is not None else "--")
            .replace("__VR15_CLASS__", vr15_cls)
            .replace("__FUND__", ("%+.4f%%" % (funding * 100)) if funding is not None else "--")
            .replace("__OI__", oi_txt)
            .replace("__H24__", fmt_num(h24, 0))
            .replace("__L24__", fmt_num(l24, 0))
            .replace("__E20__", fmt_num(e20_1h, 0))
            .replace("__E50__", fmt_num(e50_1h, 0))
            .replace("__DATA__", data_js)
            .replace("__AGENT_JS__", agent_js))

    WEB.mkdir(exist_ok=True)
    (WEB / "panorama.html").write_text(page, encoding="utf-8")
    print("OK web/panorama.html | price %s | %s" % (fmt_num(price, 0), reading))
    for r in reasons:
        print("  -", r)


if __name__ == "__main__":
    main()
