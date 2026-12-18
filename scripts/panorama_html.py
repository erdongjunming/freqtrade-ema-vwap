#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""BTC 盘面 HTML 仪表盘生成器(实时版)。

数据: Gate BTC/USDT 永续。
输出: web/panorama.html —— 通过 run_panorama.bat 启动本地分析服务并打开。
实时层: 页面加载后由浏览器 JS 直连 Gate 公共 API(CORS 已实测放行):
      - 价格/24h高低、当日 1m 分时图: 3 秒刷新
      - 15m K线+成交量+EMA、量比/funding/OI、三态读数: 60 秒刷新
      - 打开或刷新时将行情快照交给本机服务分析。
规则引擎: JS 端与 python 端同判据,读数实时重算;
      与 AI 判读并行,不一致时以巡盘日志为准。

用法: .venv/Scripts/python.exe scripts/panorama_html.py
"""
import html
import io
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

import ccxt
from panorama import (background4h, fetch_oi, fetch_oi_series, judge, oi_chg_vs_history,
                      oi_price_obs, oi_price_obs_line)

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
    """最近一根已完成K线的量 / 其前 n 根成交量中位数。最后一根通常未完成,跳过。"""
    if len(klines) < n + 2:
        return None
    base = sorted(k[5] for k in klines[-(n + 2):-2])
    middle = len(base) // 2
    base = (base[middle] if len(base) % 2
            else (base[middle - 1] + base[middle]) / 2)
    return klines[-2][5] / base if base else None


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
  .obs { color: #8b949e; font-size: 12px; margin: 0 0 12px; }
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
  .indices { display: flex; gap: 10px; margin: 0 0 14px; }
  .idx { flex: 1; background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 8px 12px; }
  .idx .l { color: #8b949e; font-size: 12px; margin-bottom: 2px; }
  .idx .v { font-size: 17px; font-weight: 700; }
  .idx .c { font-size: 13px; font-weight: 600; }
  .idx .t { color: #6e7681; font-size: 11px; }
  .news-wrap { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
  .news-col { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 10px 12px; max-height: 400px; overflow-y: auto; }
  .n-head { color: #a78bfa; font-size: 13px; font-weight: 700; margin-bottom: 6px; }
  .n-item { padding: 5px 0; border-bottom: 1px solid #21262d; font-size: 13px; line-height: 1.4; }
  .n-item:last-child { border-bottom: none; }
  .n-item a { color: #c9d1d9; text-decoration: none; }
  .n-item a:hover { color: #58a6ff; }
  .n-t { color: #6e7681; margin-right: 8px; font-size: 12px; }
  .fng-bar { height: 4px; background: #30363d; border-radius: 2px; margin-top: 6px; overflow: hidden; }
  .fng-fill { height: 100%; width: 0; background: #8b949e; border-radius: 2px; transition: width 0.5s; }
  .fng-sub { color: #6e7681; font-size: 11px; margin-top: 4px; }
  @media (max-width: 720px) { .cards { grid-template-columns: repeat(2, 1fr); } .price { font-size: 32px; } .news-wrap { grid-template-columns: 1fr; } }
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
  <div class="obs" id="oiPxObs" data-role="observation">__OIPXOBS__</div>
  <div class="indices">
    <div class="idx" id="idx-NDX"><div class="l">纳指100 (美东)</div><div class="v">--</div><div class="c">--</div><div class="t">--</div></div>
    <div class="idx" id="idx-INX"><div class="l">标普500 (美东)</div><div class="v">--</div><div class="c">--</div><div class="t">--</div></div>
    <div class="idx" id="idx-DJI"><div class="l">道指 (美东)</div><div class="v">--</div><div class="c">--</div><div class="t">--</div></div>
  </div>
  <div class="agent-box">
    <div class="a-head">AI 盘面分析 <span class="a-src" id="a-src">--</span></div>
    <div class="reading r-idle" id="a-reading">正在同步行情…</div>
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
    <div class="card"><div class="label">恐惧贪婪指数·只测热度不测方向·不作方向依据</div><div class="value" id="c-fng">--</div><div class="fng-bar"><div class="fng-fill" id="fng-fill"></div></div><div class="fng-sub" id="fng-sub">--</div></div>
  </div>
  <div class="section-title">分时走势 · 当日 1m · 黄=价格线 蓝=均价线(VWAP) · 底部=成交量柱(绿涨红跌) · 基准=北京时间当日0点<span id="intra-ts" style="float:right;font-weight:400"></span></div>
  <div id="intraday"></div>
  <div class="section-title">15m K线 · 黄=EMA20 蓝=EMA50 · 底部为成交量柱(绿涨红跌)</div>
  <div id="chart"></div>
  <div class="section-title">新闻 · 币圈=Cointelegraph+Decrypt / 美股=MarketWatch · 每 20 分钟更新 · 标题英文</div>
  <div class="news-wrap">
    <div class="news-col">
      <div class="n-head">币圈新闻</div>
      <div class="n-list" id="n-crypto">--</div>
    </div>
    <div class="news-col">
      <div class="n-head">美股新闻</div>
      <div class="n-list" id="n-stocks">--</div>
    </div>
  </div>
  <div class="foot">价格+分时 3s 刷新 / 15m K线与指标 60s 刷新 / 美股指数+新闻 60s 刷新 · 打开或刷新页面时更新 AI 分析（优先 Codex，备用 Hermes）· 与实时读数不一致时以巡盘日志为准 · 数据: Gate + 腾讯行情,浏览器直连</div>
<script src="lightweight-charts.standalone.production.js"></script>
<script>__AGENT_JS__</script>
<script>__NEWS_JS__</script>
<script>
const DATA = __DATA__;
const UP = 'rgba(63,185,80,0.45)', DOWN = 'rgba(248,81,73,0.45)';
const el = (id) => document.getElementById(id);
const fmtN = (x, d) => (x === null || x === undefined || isNaN(x)) ? '--' : Number(x).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });

function makeChart(id, height, extra) {
  const elm = el(id);
  const base = {
    width: elm.clientWidth || 1000,
    height: height,
    autoSize: true,
    layout: { background: { type: 'solid', color: '#0d1117' }, textColor: '#8b949e' },
    grid: { vertLines: { color: 'rgba(48,54,61,0.35)' }, horzLines: { color: 'rgba(48,54,61,0.35)' } },
    timeScale: { timeVisible: true, secondsVisible: false, borderColor: '#30363d' },
    rightPriceScale: { borderColor: '#30363d' },
    crosshair: { mode: 0 },
  };
  return LightweightCharts.createChart(elm, Object.assign(base, extra || {}));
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
  if (!klines || !klines.length) return;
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
let healCount = 0;
let healCount15 = 0;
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
const g = async (path) => {
  const r = await fetch(API + path, { cache: 'no-store', signal: AbortSignal.timeout(15000) });
  if (!r.ok) throw new Error('Gate ' + r.status);
  return r.json();
};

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
    // 当日基准 = 北京时间 0 点(UTC 0 点前推 8h),与标题「当日0点开盘」一致
    const dayStart = Math.floor(Date.now() / 1000 / 86400) * 86400 - 8 * 3600;
    const kl = normK(d.filter((k) => k.t >= dayStart));
    healCount++;
    if (healCount % 100 === 0) { paintIntra(kl); } else { paintIntraInc(kl); }
    const tsel = el('intra-ts');
    if (tsel) {
      tsel.textContent = '同步 ' + new Date().toLocaleTimeString('zh-CN', { hour12: false });
      tsel.style.color = '#3fb950';
    }
  }).catch(() => {
    const tsel = el('intra-ts');
    if (tsel) { tsel.textContent = '同步失败'; tsel.style.color = '#f85149'; }
  });
}

function vrOf(klines) {
  if (!klines || klines.length < 22) return null;
  const volumes = klines.slice(-22, -2).map((k) => k[5]).sort((a, b) => a - b);
  const middle = Math.floor(volumes.length / 2);
  const base = volumes.length % 2
    ? volumes[middle]
    : (volumes[middle - 1] + volumes[middle]) / 2;
  const last = klines[klines.length - 2][5];
  return base > 0 ? last / base : null;
}

function judgeRT(d) {
  // v3.2 判定输入白名单: price/h24/l24/vr1h/vr15/funding/e20/e50/klines15/k1h(结构定方向);
  // OI×价格四态只是观察行(非开仓依据), 禁止进入本函数。
  const fb = [];
  const volumeReasons = [];
  // v3.1: 只扫近 6 根已完成K线(最后一根盘中未收盘,收盘前不作数)
  for (let i = Math.max(0, d.klines15.length - 7); i < d.klines15.length - 1; i++) {
    const k = d.klines15[i];
    const before = (d.k1h || []).filter((hour) => hour[0] < k[0]).slice(-24);
    if (before.length < 24) continue;
    const h24Before = Math.max(...before.map((hour) => hour[2]));
    const l24Before = Math.min(...before.map((hour) => hour[3]));
    const eventReasons = [];
    if (k[2] > h24Before && k[4] < h24Before) eventReasons.push('假突破24h高后收回');
    if (k[3] < l24Before && k[4] > l24Before) eventReasons.push('假突破24h低后收回');
    fb.push(...eventReasons);
    if (eventReasons.length && i >= 20) {
      const volumes = d.klines15.slice(i - 20, i).map((bar) => bar[5]).sort((a, b) => a - b);
      const base = (volumes[9] + volumes[10]) / 2;
      const eventVr = base > 0 ? k[5] / base : null;
      if (eventVr !== null && eventVr > 1.5) volumeReasons.push('假突破伴随放量(15m量比 ' + eventVr.toFixed(1) + ')');
    }
  }
  const fbv = volumeReasons.length > 0;
  const reversalReasons = fb.concat(volumeReasons);

  const exhaustionReasons = [];
  if (d.vr1h !== null && d.vr1h !== undefined && d.vr1h > 2.5) exhaustionReasons.push('1h高潮量(量比 ' + d.vr1h.toFixed(1) + ' > 2.5)·时段相关·勿追(非转势)');
  if (d.h24 && d.price >= d.h24 * 0.995 && d.vr1h !== null && d.vr1h < 0.8) exhaustionReasons.push('缩量逼近24h高(量价背离嫌疑)');
  if (d.funding !== null && d.funding !== undefined && Math.abs(d.funding) > 0.0005) exhaustionReasons.push('费率极端(' + (d.funding * 100).toFixed(3) + '%)·82天0触发·未检验');
  if (fb.length && !fbv) exhaustionReasons.push(...fb, '收回未放量,警惕反手');

  if (fbv && exhaustionReasons.length) return ['冲突:反转确认+衰竭警告', reversalReasons.concat(exhaustionReasons, ['（冲突，默认不出手）'])];
  if (fbv) return ['反转确认', reversalReasons];
  if (exhaustionReasons.length) return ['衰竭警告', exhaustionReasons];
  if (d.e20 !== null && d.e20 !== undefined && d.e50 !== null && d.e50 !== undefined) {
    if (d.price > d.e20 && d.e20 > d.e50) return ['延续(多)', ['1h多头排列 C>E20>E50']];
    if (d.price < d.e20 && d.e20 < d.e50) return ['延续(空)', ['1h空头排列 C<E20<E50']];
  }
  return ['垃圾时间', ['1h EMA纠缠,结构不清']];
}

const READING_CLS = { '延续(多)': 'r-continue', '延续(空)': 'r-continue', '衰竭警告': 'r-warn', '冲突:反转确认+衰竭警告': 'r-warn', '反转确认': 'r-reverse', '垃圾时间': 'r-idle', '启动中': 'r-idle' };
let curOi = null, curOiTs = null;

// ---- v3.2 OI×价格 四态观察(只记录·非开仓依据; 不进 judgeRT 判定) ----
let curK5 = null, lastStats = null;
function oiPriceObs(stats, k5, nowSec) {
  const empty = () => ({ label: '缺数', oi_pct: null, px_pct: null });
  const uniqueMap = (rows, timeOf, valueOf) => {
    const values = Object.create(null), duplicates = new Set();
    (rows || []).forEach((row) => {
      if (!row) return;
      const rawTime = timeOf(row), rawValue = valueOf(row);
      if (rawTime == null || rawValue == null) return;
      const time = Number(rawTime);
      if (!Number.isFinite(time)) return;
      const key = String(time);
      if (Object.prototype.hasOwnProperty.call(values, key) || duplicates.has(key)) {
        duplicates.add(key);
        delete values[key];
        return;
      }
      const value = Number(valueOf(row));
      if (Number.isFinite(value)) values[key] = value;
      else duplicates.add(key);
    });
    return values;
  };
  const oiMap = uniqueMap(stats, (s) => s.time, (s) => s.open_interest);
  const pxMap = uniqueMap(k5, (k) => Math.floor(Number(k[0]) / 1000), (k) => k[4]);
  const now = nowSec != null ? nowSec : Math.floor(Date.now() / 1000);
  const done = [...new Set((stats || []).filter((s) => s && s.time != null).map((s) => Number(s.time)))]
    .filter((t) => Number.isFinite(t) && t % 300 === 0 && t + 300 <= now).sort((a, b) => a - b);
  const out = { w5: empty(), w25: empty(), w90: empty() };
  if (!done.length) return out;
  const T = done[done.length - 1];
  const seg = (key, startT, endT) => {
    const o0 = oiMap[startT], o1 = oiMap[endT], p0 = pxMap[startT], p1 = pxMap[endT];
    if (o0 == null || o1 == null || p0 == null || p1 == null || o0 <= 0 || p0 <= 0) { out[key] = empty(); return; }
    const oiPct = (o1 / o0 - 1) * 100, pxPct = (p1 / p0 - 1) * 100;
    if (!Number.isFinite(oiPct) || !Number.isFinite(pxPct)) { out[key] = empty(); return; }
    if (Math.abs(oiPct) < 1e-6 || Math.abs(pxPct) < 1e-6) { out[key] = { label: '持平', oi_pct: oiPct, px_pct: pxPct }; return; }
    out[key] = { label: (oiPct > 0 ? '增仓' : '减仓') + (pxPct > 0 ? '上涨' : '下跌'), oi_pct: oiPct, px_pct: pxPct };
  };
  seg('w5', T - 300, T);
  seg('w25', T - 1800, T - 300);
  seg('w90', T - 7200, T - 1800);
  return out;
}
function oiPriceObsText(o) {
  const f = (w, name) => (w && w.oi_pct != null)
    ? name + ' ' + w.label + '(OI' + (w.oi_pct >= 0 ? '+' : '') + w.oi_pct.toFixed(2) + '%/价' + (w.px_pct >= 0 ? '+' : '') + w.px_pct.toFixed(2) + '%)'
    : name + ' 缺数(NA/NA)';
  return '观察: OI×价格四态(非开仓依据) | ' + f(o.w5, '5m') + ' | ' + f(o.w25, '前25m') + ' | ' + f(o.w90, '前90m');
}
function renderObs() {
  const box = el('oiPxObs');
  if (!box || !lastStats) return;
  box.textContent = oiPriceObsText(oiPriceObs(lastStats, curK5));
}
function fetchK5() {
  g('/api/v4/futures/usdt/candlesticks?contract=BTC_USDT&interval=5m&limit=30')
    .then((d) => { curK5 = Array.isArray(d) && d.length ? normK(d) : null; renderObs(); })
    .catch(() => { curK5 = null; renderObs(); });
}

function updAll(withAnalysis = false) {
  fetchK5();
  const jobs = [
    g('/api/v4/futures/usdt/candlesticks?contract=BTC_USDT&interval=15m&limit=300'),
    g('/api/v4/futures/usdt/candlesticks?contract=BTC_USDT&interval=1h&limit=300'),
    g('/api/v4/futures/usdt/contracts/BTC_USDT'),
    g('/api/v4/futures/usdt/contract_stats?contract=BTC_USDT&interval=5m&limit=30').catch(() => []),
    g('/api/v4/futures/usdt/candlesticks?contract=BTC_USDT&interval=4h&limit=120'),
  ];
  Promise.all(jobs).then((rs) => {
    const k15 = normK(rs[0]), k1h = normK(rs[1]), contract = rs[2], stats = rs[3], k4h = normK(rs[4]);
    if (k15.length < 22 || k1h.length < 50 || k4h.length < 50) throw new Error('行情不足');
    healCount15++;
    if (healCount15 % 5 === 0) { paint15(k15, false); } else { paint15Inc(k15); }
    const vr1h = vrOf(k1h), vr15 = vrOf(k15);
    const funding = contract.funding_rate;
    let oi = null, oiTs = null;
    if (Array.isArray(stats) && stats.length) {
      oi = stats[stats.length - 1].open_interest;
      oiTs = stats[stats.length - 1].time;
    }
    lastStats = stats;
    renderObs();
    const oiPrev = curOi, oiPrevTs = curOiTs;
    curOi = oi;
    curOiTs = oiTs;
    const closes1h = k1h.map((k) => k[4]);
    const e20a = emaArr(closes1h, 20), e50a = emaArr(closes1h, 50);
    const e20 = e20a.length ? e20a[e20a.length - 1] : null;
    const e50 = e50a.length ? e50a[e50a.length - 1] : null;
    const closes4h = k4h.map((k) => k[4]);
    const e20b = emaArr(closes4h, 20), e50b = emaArr(closes4h, 50);
    const e20_4h = e20b.length ? e20b[e20b.length - 1] : null;
    const e50_4h = e50b.length ? e50b[e50b.length - 1] : null;
    const c4h = closes4h[closes4h.length - 1];
    const bg4h = e20_4h === null || e50_4h === null ? '数据不足'
      : c4h > e20_4h && e20_4h > e50_4h ? '多'
      : c4h < e20_4h && e20_4h < e50_4h ? '空' : '纠缠';
    const price = k15[k15.length - 1][4];
    const h24 = Math.max.apply(null, k1h.slice(-24).map((k) => k[2]));
    const l24 = Math.min.apply(null, k1h.slice(-24).map((k) => k[3]));
    const jd = judgeRT({ price: price, h24: h24, l24: l24, vr1h: vr1h, vr15: vr15, funding: funding, e20: e20, e50: e50, klines15: k15, k1h: k1h });
    el('c-vr1h').textContent = vr1h === null ? '--' : 'x' + vr1h.toFixed(2);
    el('c-vr1h').className = 'value ' + (vr1h > 2.5 ? 'hot' : '');
    el('c-vr15').textContent = vr15 === null ? '--' : 'x' + vr15.toFixed(2);
    el('c-vr15').className = 'value ' + (vr15 > 2.5 ? 'hot' : '');
    el('c-fund').textContent = (funding === null || funding === undefined) ? '--' : (funding >= 0 ? '+' : '') + (funding * 100).toFixed(4) + '%';
    let oiTxt = oi ? (oi / 1e8).toFixed(2) + '亿张' : '--';
    if (oi !== null && oiTs != null && oiTs === oiPrevTs) oiTxt += ' 未更新';
    else if (oi && oiPrev && !(oiPrevTs > 0 && oiTs % 300 === 0 && oiTs - oiPrevTs === 300)) oiTxt += ' 不可比';
    else if (oi && oiPrev) oiTxt += ' (' + ((oi - oiPrev) / oiPrev * 100).toFixed(2) + '%)';
    oiTxt += ' (5m)';
    el('c-oi').textContent = oiTxt;
    el('c-e20').textContent = fmtN(e20, 0);
    el('c-e50').textContent = fmtN(e50, 0);
    const rd = el('r-reading');
    rd.textContent = jd[0];
    rd.className = 'reading ' + (READING_CLS[jd[0]] || 'r-idle');
    el('r-reasons').textContent = '判定(实时): ' + jd[1].join('; ') + '; 4h: ' + bg4h;
    el('p-ts').textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });
    if (withAnalysis) {
      if (funding == null || !String(funding).trim() || vr1h == null || vr15 == null)
        throw new Error('指标不足');
      requestAnalysis({ price, h24, l24, vr1h, vr15, funding: Number(funding),
                        e20, e50, e20_4h, e50_4h, reading: jd[0] });
    }
  }).catch(() => {
    if (withAnalysis) analysisFailed('行情同步失败，请刷新重试');
  });
}

// ---- 仅在打开或刷新页面时请求一次 AI 分析 ----
const analysisKey = 'btc-panorama.lastAnalysis';
function renderAgent(a, warning = '') {
  const rd = el('a-reading');
  rd.textContent = a.reading;
  rd.className = 'reading ' + (READING_CLS[a.reading] || 'r-idle');
  el('a-reasons').textContent = '理由：' + a.reasons;
  el('a-advice').textContent = '观察：' + a.advice;
  const price = a.price ? ' · 参考价 ' + fmtN(a.price, 1) : '';
  el('a-src').textContent = warning + (a.source || '') + ' · ' + (a.ts || '--') + price;
}
function analysisFailed(message) {
  let last;
  try { last = JSON.parse(localStorage.getItem(analysisKey)); } catch {}
  if (!last?.reading) last = window.AGENT_ANALYSIS;
  if (last?.reading) {
    renderAgent(last, message + ' · 历史分析 · ');
  } else {
    el('a-src').textContent = message;
    el('a-reading').textContent = '暂无分析';
  }
}
async function requestAnalysis(snapshot) {
  if (location.protocol === 'file:') return analysisFailed('请从桌面快捷方式打开');
  el('a-src').textContent = '优先 Codex · 备用 Hermes';
  el('a-reading').textContent = '正在分析…';
  try {
    const res = await fetch('/api/analysis', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(snapshot), signal: AbortSignal.timeout(125000)
    });
    if (res.status === 429) return analysisFailed('分析繁忙，请稍后刷新');
    if (res.status === 400) return analysisFailed('行情数据异常，请刷新重试');
    if (res.status === 502) return analysisFailed('两条通路均失败，请刷新重试');
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const a = await res.json();
    renderAgent(a);
    try { localStorage.setItem(analysisKey, JSON.stringify(a)); } catch {}
  } catch {
    analysisFailed('分析服务未响应，请从桌面快捷方式重新打开');
  }
}

// ---- 美股指数条(腾讯行情直连, CORS *, GBK 编码) ----
async function updIndices() {
  try {
    const resp = await fetch('https://qt.gtimg.cn/q=usNDX,usINX,usDJI');
    const buf = await resp.arrayBuffer();
    const txt = new TextDecoder('gbk').decode(buf);
    const re = /v_us(\w+)="([^"]*)"/g;
    let m;
    while ((m = re.exec(txt)) !== null) {
      const name = m[1];
      const f = m[2].split('~');
      const box = el('idx-' + name);
      if (!box || f.length < 33) continue;
      const price = Number(f[3]);
      const chgPct = Number(f[32]);
      const tm = m[2].match(/\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}/);
      box.querySelector('.v').textContent = isNaN(price) ? '--' : Number(price).toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 0 });
      const c = box.querySelector('.c');
      c.textContent = isNaN(chgPct) ? '--' : (chgPct >= 0 ? '+' : '') + chgPct.toFixed(2) + '%';
      c.className = 'c ' + (chgPct >= 0 ? 'chg-up' : 'chg-down');
      box.querySelector('.t').textContent = tm ? tm[1] : '--';
    }
  } catch (e) {}
}

// ---- 新闻区(快照动态重载) ----
function mkNewsList(elId, items) {
  const box = el(elId);
  box.textContent = '';
  if (!items || !items.length) {
    box.textContent = '暂无';
    return;
  }
  for (const it of items) {
    const row = document.createElement('div');
    row.className = 'n-item';
    const t = document.createElement('span');
    t.className = 'n-t';
    t.textContent = it.time;
    const a = document.createElement('a');
    a.href = it.link;
    a.target = '_blank';
    a.rel = 'noopener';
    a.textContent = it.title;
    row.appendChild(t);
    row.appendChild(a);
    box.appendChild(row);
  }
}
function renderNews() {
  const n = window.BTC_NEWS;
  if (!n) return;
  mkNewsList('n-crypto', n.crypto);
  mkNewsList('n-stocks', n.stocks);
}
function loadNews() {
  const s = document.createElement('script');
  s.src = 'news.js?t=' + Date.now();
  s.onload = function() { renderNews(); s.remove(); };
  s.onerror = function() { s.remove(); };
  document.head.appendChild(s);
}

// ---- 恐惧贪婪指数(alternative.me, CORS *, 每日更新, 页面开着时 60s 刷新) ----
function updFng() {
  fetch('https://api.alternative.me/fng/?limit=2').then((r) => r.json()).then((d) => {
    const cur = d.data && d.data[0], prev = d.data && d.data[1];
    if (!cur) return;
    const v = Number(cur.value);
    const cls = { 'Extreme Fear': '极度恐惧', 'Fear': '恐惧', 'Neutral': '中性', 'Greed': '贪婪', 'Extreme Greed': '极度贪婪' }[cur.value_classification] || '--';
    const hue = Math.max(0, Math.min(120, Math.round(v * 1.2)));
    el('c-fng').textContent = v + ' · ' + cls;
    el('c-fng').style.color = 'hsl(' + hue + ', 70%, 55%)';
    const fill = el('fng-fill');
    fill.style.width = v + '%';
    fill.style.background = 'hsl(' + hue + ', 70%, 50%)';
    const pv = prev ? Number(prev.value) : null;
    el('fng-sub').textContent = (pv !== null && !isNaN(pv)) ? '24h 前 ' + pv + ' (' + (v >= pv ? '+' : '') + (v - pv) + ')' : '--';
  }).catch(() => {});
}

updIntra();
updAll(true);
updIndices();
renderNews();
loadNews();
updFng();
setInterval(updIntra, 3000);
setInterval(updAll, 60000);
setInterval(updIndices, 60000);
setInterval(loadNews, 60000);
setInterval(updFng, 60000);
</script>
</body>
</html>
"""


def fmt_num(x, dec=0):
    if x is None:
        return "--"
    return ("{:,." + str(dec) + "f}").format(x)


def main():
    fast = "--fast" in sys.argv
    if fast:
        # 快模式: 跳过全部数据抓取。页面实时层(JS)加载后 3 秒内自拉最新数据填充。
        price = chg = e20_1h = e50_1h = vr1h = vr15 = h24 = l24 = oi = oi_chg = funding = None
        k15 = []
        reading, reasons = "启动中", ["页面实时层启动中,数据 3 秒内填充"]
        obs_line = "观察: OI×价格四态(非开仓依据) | 等待数据…"
    else:
        ex = ccxt.gate({"options": {"defaultType": "swap"}, "enableRateLimit": True, "timeout": 20000})
        tick = ex.fetch_ticker(SYM)
        k1h = ex.fetch_ohlcv(SYM, "1h", limit=300)
        k15 = ex.fetch_ohlcv(SYM, "15m", limit=300)
        k4h = ex.fetch_ohlcv(SYM, "4h", limit=120)
        fr = ex.fetch_funding_rate(SYM)
        funding = fr.get("fundingRate")

        price = tick["last"]
        chg = None
        if len(k1h) >= 25:
            ref = k1h[-25][4]  # 24h 前那根 1h K 线收盘价,自算涨跌幅(不信任 ccxt percentage 字段)
            chg = (price - ref) / ref * 100 if ref else None

        closes1h = [k[4] for k in k1h]
        e20_1h = ema(closes1h, 20)[-1] if len(closes1h) >= 20 else None
        e50_1h = ema(closes1h, 50)[-1] if len(closes1h) >= 50 else None
        vr1h = vol_ratio(k1h)
        vr15 = vol_ratio(k15)
        h24 = max(k[2] for k in k1h[-24:])
        l24 = min(k[3] for k in k1h[-24:])
        k5 = ex.fetch_ohlcv(SYM, "5m", limit=30)
        oi_series = fetch_oi_series(limit=30)
        oi, oi_ts = (oi_series[-1][1], oi_series[-1][0]) if oi_series else (None, None)
        oi_chg = oi_chg_vs_history(oi, oi_ts, HIST)
        obs_line = oi_price_obs_line(oi_price_obs(oi_series, [(int(k[0] // 1000), k[4]) for k in k5]))

        d = {
            "price": price, "h24": h24, "l24": l24,
            "e20_1h": e20_1h, "e50_1h": e50_1h,
            "vr1h": vr1h, "vr15": vr15,
            "funding": funding, "k15": k15, "k1h": k1h,
        }
        reading, reasons = judge(d)
        reasons.append("4h: " + background4h(k4h)[2:])

    data_js = json.dumps({"klines15": k15})

    agent_js = ""
    af = WEB / "analysis.js"
    if af.exists():
        try:
            agent_js = af.read_text(encoding="utf-8").strip()
        except Exception:
            agent_js = ""

    news_js = "window.BTC_NEWS = null;"
    nf = WEB / "news.js"
    if nf.exists():
        try:
            news_js = nf.read_text(encoding="utf-8").strip()
        except Exception:
            news_js = "window.BTC_NEWS = null;"

    reading_cls = {"延续(多)": "r-continue", "延续(空)": "r-continue",
                   "衰竭警告": "r-warn", "冲突:反转确认+衰竭警告": "r-warn",
                   "反转确认": "r-reverse", "垃圾时间": "r-idle", "启动中": "r-idle"}[reading]
    chg_cls = "chg-up" if (chg is not None and chg >= 0) else "chg-down"
    chg_txt = ("%+.2f%%" % chg) if chg is not None else "--"
    oi_txt = ("%s亿张" % fmt_num(oi / 1e8, 2)) if oi else "--"
    if oi_chg == "stale":
        oi_txt += " 未更新"
    elif oi_chg == 'gap':
        oi_txt += ' 不可比'
    elif oi_chg is not None:
        oi_txt += " (%.2f%%)" % oi_chg
    oi_txt += " (5m)"

    vr1h_cls = "hot" if (vr1h is not None and vr1h > 2.5) else ""
    vr15_cls = "hot" if (vr15 is not None and vr15 > 2.5) else ""

    page = (HTML
            .replace("__TS__", datetime.now(CST).strftime("%Y-%m-%d %H:%M"))
            .replace("__PRICE__", fmt_num(price, 0))
            .replace("__CHG__", chg_txt)
            .replace("__CHG_CLASS__", chg_cls)
            .replace("__READING__", reading)
            .replace("__READING_CLASS__", reading_cls)
            .replace("__REASONS__", html.escape("判定: " + "; ".join(reasons)))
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
            .replace("__OIPXOBS__", html.escape(obs_line))
            .replace("__AGENT_JS__", agent_js)
            .replace("__NEWS_JS__", news_js))

    WEB.mkdir(exist_ok=True)
    (WEB / "panorama.html").write_text(page, encoding="utf-8")
    print("OK web/panorama.html | price %s | %s" % (fmt_num(price, 0), reading))
    for r in reasons:
        print("  -", r)


if __name__ == "__main__":
    main()
