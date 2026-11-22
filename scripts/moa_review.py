#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""MoA 式交叉审查: qwen + deepseek 独立审查策略规格书。

输出打印到 stdout 并存 user_data/moa_review.txt。
"""
import io
import sys
import json
import os
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

SPEC = """# BTC 手动交易辅助系统 - 策略规格书

## 背景与约束
- 本金 7 USDT,币安 BTC 永续合约,20x 杠杆,单笔保证金 3 USDT(全场 2 发子弹)
- 定位:彩票/学费。手动交易,系统只做监控与判读,从不下单
- 数据:Gate 1h/15m K线、成交量、funding、OI(与币安价差小,直连可用)
- 交易者硬规则:同日最多 2 笔、单仓、日亏 2 USDT 或连亏 2 笔停手

## 三态判读(规则引擎,优先级从高到低)
1. 反转确认:近 6 根 15m 内假突破 24h 高/低(突破后收盘收回) + 15m 量比 > 1.5
2. 衰竭警告:1h 量比 > 2.5(高潮量) / 价格≥24h高×0.995 且 1h 量比 < 0.8(缩量逼高) / |funding| > 0.05% / 假突破未放量
3. 延续:1h C>E20>E50(多) 或 C<E20<E50(空)
4. 垃圾时间:EMA 纠缠
- 量比定义:最近一根已完成 K 线的量 / 其前 20 根均量

## 操作纪律
- 反手建议只在「反转确认」态给出;延续态只顺势
- 任何操作带止损(1.5%~3%)与 ≥1:2 止盈;「不出手」是合法且高频的结论
- 不预测涨跌,只描述赔率结构与触发条件

## 历史回测(同源判据的自动化策略 EmaVwapBTC)
- 近 30 天:+132%,19 笔,胜率 47.4%,回撤 37.7%
- 近 80 天:-60%,36 笔,胜率 33.3%,回撤 72.1%,含 38 天连亏期
- 已结论:无稳定 edge,业绩由行情窗口决定

## 待审问题
1. 判据阈值(2.5 / 1.5 / 0.8 / 6根 / 24h锚 / 前20根均量)哪些最脆弱?如何做参数稳健性检验?
2. 36 笔样本约束下,这套系统"优化"的合理预期是什么?什么优化是虚假的?
3. 手动执行场景下,三态框架最大的统计陷阱是什么?
4. 7 USDT / 2 发子弹约束下,策略优化的正确目标函数是什么(期望值?生存率?教训质量)?
5. 若只能改三处,最该改哪里?"""

PROMPT = (
    "你是量化交易策略审查专家,实务导向,拒绝客套。请独立审查以下策略规格书,"
    "输出五部分,与待审问题一一对应,要点清晰:\n\n"
    "=== 规格书 ===\n" + SPEC
)


def deepseek_key():
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment")
        v, _ = winreg.QueryValueEx(k, "DEEPSEEK_API_KEY")
        return v
    except Exception:
        return None


def call(api, key, model):
    payload = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": PROMPT}],
        "temperature": 0.3,
    }).encode("utf-8")
    req = urllib.request.Request(
        api + "/chat/completions",
        data=payload,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    )
    return json.load(urllib.request.urlopen(req, timeout=120))["choices"][0]["message"]["content"]


out = []

# 1. qwen
try:
    key = os.environ.get("DKL_NOTE_EXTERNAL_API_KEY")
    base = os.environ.get("DKL_NOTE_EXTERNAL_BASE_URL")
    model = os.environ.get("DKL_NOTE_EXTERNAL_MODEL", "qwen-plus")
    r = call(base, key, model)
    print("=== QWEN (" + model + ") ===")
    print(r)
    out.append("=== QWEN (" + model + ") ===\n" + r)
except Exception as e:
    print("QWEN ERROR:", str(e))
    out.append("=== QWEN ===\nERROR: " + str(e))

# 2. deepseek
try:
    key = deepseek_key()
    if key:
        r = call("https://api.deepseek.com/v1", key, "deepseek-chat")
        print("=== DEEPSEEK (deepseek-chat) ===")
        print(r)
        out.append("=== DEEPSEEK (deepseek-chat) ===\n" + r)
    else:
        print("DEEPSEEK key not found in registry")
        out.append("=== DEEPSEEK ===\nkey not found in registry")
except Exception as e:
    print("DEEPSEEK ERROR:", str(e))
    out.append("=== DEEPSEEK ===\nERROR: " + str(e))

open("user_data/moa_review.txt", "w", encoding="utf-8").write("\n\n".join(out))
print("\n[ok] saved to user_data/moa_review.txt")
