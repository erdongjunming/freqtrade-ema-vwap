# CODEX_TASK：趋势判断逻辑修复与优化

外部审查（Codex 独立审计）确认 4 个缺陷 + 1 个多周期优化。全部为修 bug 与口径统一，判据阈值数值一律不动。

## 红线（违反即作废）
- 不改任何判据阈值：量比 2.5/1.5/0.8、funding 0.05%、EMA 周期 20/50、反转窗口 6 根 15m
- 不动 scripts/write_analysis.py、web/analysis.js、web/news.js、scripts/news_fetch.py
- 不动 user_data/panorama_history.jsonl 历史数据
- 不动新闻/情绪/美股指数/分时图模块
- 不 commit、不改 CODEX_TASK.md 以外无关文件

## 任务 1：1h K线窗口 60→300 根统一（EMA 预热 bug）
- scripts/panorama.py：`fetch_ohlcv(SYM, "1h", limit=60)` → limit=300
- scripts/panorama_html.py 模板 JS updAll()：`interval=1h&limit=60` → `interval=1h&limit=300`
- 已知证据：60 根算 EMA50≈45,371 vs 300 根≈46,273（差 901 点）
- 不变项：h24/l24 仍用 k1h.slice(-24) 计算；vol_ratio 前 20 根中位数逻辑不变

## 任务 2：反转判定锚点修复（panorama.py judge() + panorama_html.py judgeRT() 同步改）
现状 bug：h24/l24 取「最新 24 根 1h 高低」，已包含被检的近 6 根 15m K 线 → 同步数据下「15m 突破 24h 高/低」严格不可能成立。
修复规格：
- 对每根被检 15m K 线（近 6 根），其突破锚 = 该 K 线**开盘时间之前**的 24 根 1h K 线的最高价/最低价（h24_before/l24_before）。实现：遍历近 6 根 15m 线，对每根用 k1h 中 t < 该 15m 线开盘 t 的最近 24 根取 max(high)/min(low)
- 判定破高：事件 K 线 high > h24_before 且 close < h24_before → 记「假突破24h高后收回」
- 判定破低：事件 K 线 low < l24_before 且 close > l24_before → 记「假突破24h低后收回」
- 放量：改用该事件 K 线**自身量比**（自身量 / 其前 20 根 15m 成交量中位数 > 1.5）
- 破高/破低分开记录；理由文本不变（「假突破24h高后收回」「假突破24h低后收回」）
- python judge() 需要 k1h 数据：main() 已拉 k1h，把 k1h 传入 d 字典（新增键 "k1h"），judge 内部读取
- JS judgeRT() 同样修改：updAll 已有 k1h（300 根），d 传入增加 k1h

## 任务 3：OI 口径 5m 数据 + 时间戳去重
- scripts/panorama.py fetch_oi()：contract_stats `interval=1h&limit=2` → `interval=5m&limit=2`（取最后一根）
- 快照 jsonl 新增字段 `oi_ts`（该 OI 数据点的时间戳，来自 API 返回）
- oi_chg_vs_history()：比较上一条 jsonl 的 oi 和 oi_ts；若 oi_ts 相同 → 返回特殊标记（如 "stale"），调用方显示「未更新」而非环比%
- 输出文本快照 OI 行格式保持 `OI x.xx亿张` + 环比或「未更新」，附加 `(5m)` 说明采样粒度
- 保持 append 模式，绝不改写历史 jsonl 行

## 任务 4：EmaVwapBTC 交叉逻辑修复（user_data/strategies/EmaVwapBTC.py）
现状 bug：交叉当根即进候选；多头突破用「当根最高价 >= 当根最高价」恒真判断。
修复规格：
- 交叉**收盘后**才登记候选（候选状态从下一根起生效）
- 多头突破：候选生效后，仅随后 3 根内某根收盘价 > 交叉 K 线最高价 → 触发；空头对称：收盘价 < 交叉 K 线最低价
- 一次触发后候选结束；3 根窗口过期则候选作废
- UTC 0 点 VWAP 重置交叉保持原有行为不改语义
- 该策略不在运行中，无运行时风险；改动后不跑回测（回测另行安排）

## 任务 5：4h 背景接入三态判读（多周期优化）
- scripts/panorama.py：新增拉 4h K线（fetch_ohlcv limit=120），算 4h EMA20/EMA50 排列 → 背景标记：4h多（C>E20>E50）/4h空（C<E20<E50）/4h纠缠；快照文本新增一行「背景: 4h xx」
- jsonl 快照新增字段 bg4h
- scripts/panorama_html.py JS：updAll 增加拉 `interval=4h&limit=120`，判读理由区显示「4h: xx」（追加到 r-reasons 文本或独立显示），读数本身仍由 1h+15m 决定（背景不改读数）
- 页面指标卡区可加一张「4h 背景」卡（可选，若加则 id=c-bg4h）

## 自验（Codex 必须实跑并贴输出）
1. `.venv/Scripts/python.exe scripts/panorama.py` 实跑成功，输出含「背景: 4h」
2. `.venv/Scripts/python.exe scripts/panorama_html.py --fast` 生成成功
3. `.venv/Scripts/python.exe scripts/signal_compare.py` 运行不报错（若 import 接口变化需兼容）
4. grep 验证判据阈值未变：`grep -n "2.5\|1.5\|0.8\|0.05" scripts/panorama.py | head`
5. 完成后报告：每个任务的改法一句话 + 实跑输出摘要 + 遗留风险
