# 盘面判读系统改造任务书（Codex 执行）

背景：BTC 手动交易辅助系统，三态判读规则引擎，python/JS 两端同口径。本次改造是**结构修复**（量比稳健化 + 冲突显式化），**不是参数优化**。

## 任务 1：scripts/panorama.py

### 1a. vol_ratio() 中位数化
- 现状：`base = sum(k[5] for k in klines[-(n + 2):-2]) / n`（前 n 根均量）
- 改为：同一切片取**中位数**（`statistics.median`），函数签名、返回值语义不变（量比 = 最近完成 K 线量 / base），n 仍默认 20

### 1b. judge() 冲突显式化（打分制替代优先级覆盖）
现状是优先级覆盖式（反转确认 > 衰竭 > 延续 > 垃圾）。改为打分制，规则精确如下：

- `FB` = 近 6 根 15m 存在假突破（突破 24h 高/低后收盘收回）
- `FBV` = FB 且 vr15 > 1.5
- `EXH` = 任一衰竭类信号成立（1h 量比 > 2.5 / 缩量逼高 / |funding| > 0.05% / FB 未放量）
- 读数映射：
  - FBV 且 EXH → reading = `"冲突:反转确认+衰竭警告"`，reasons 两方理由全部列出
  - FBV 且非 EXH → `"反转确认"`
  - 非 FBV 且 EXH → `"衰竭警告"`
  - 非 FBV 且非 EXH 且 1h 多头排列 → `"延续(多)"`
  - 非 FBV 且非 EXH 且 1h 空头排列 → `"延续(空)"`
  - 其余 → `"垃圾时间"`
- 约束：
  - `judge()` 返回 `(reading, reasons)` 结构不变
  - `"冲突:"` 前缀是唯一新语法；冲突态操作含义 = 不出手（在代码注释说明）
  - **判据数值一律不动**（2.5 / 1.5 / 0.8 / 0.995 / 0.0005 / 6 根 / 20 根窗口）——本次不是参数优化
  - panorama.py 的输出格式（快照文本字段顺序）不变，哨兵依赖它

## 任务 2：scripts/panorama_html.py（JS 端同口径）

### 2a. vrOf() 中位数化
现状 JS 端累加求均。改为同切片中位数（自行实现：升序后取中间值，偶数长度取两中值平均）。

### 2b. judgeRT() 同款打分 + 冲突逻辑
与任务 1b 完全同口径。`READING_CLS` 增加 `"冲突:反转确认+衰竭警告"` 映射到 `r-warn`（橙色样式）。冲突态在 reasons 文案末尾追加「（冲突，默认不出手）」。

## 任务 3：新建 scripts/signal_compare.py

目的：用历史 1h 数据做 sanity check（**只统计，不调参，不优化**）。

数据（先打印列名确认再解析）：
- `user_data/data/gate/futures/BTC_USDT_USDT-1h-futures.feather`（K线+成交量）
- `user_data/data/gate/futures/BTC_USDT_USDT-1h-funding_rate.feather`
- `user_data/data/gate/futures/BTC_USDT_USDT-1h-mark.feather`

输出统计报告（print 即可）：
1. **量比口径对比**：前 20 根均量 vs 前 20 根中位数，两种口径下「量比 > 2.5」的触发次数、触发时段（UTC 小时）分布
2. **三态信号触发次数**：按任务 1b 新逻辑在历史 1h 数据上统计各读数次数（FB/FBV 需 15m 数据，记 0 并注明「无 15m 数据未计入」）
3. **条件收益 sanity check**：每种信号触发后 4h/8h 的 close 变化均值/中位数
4. 报告末尾注明样本起止日期

约束：只统计现状与新逻辑，**不做任何阈值搜索**；缺依赖（如 pyarrow）就在报告中说明，**不要 pip install**。

## 验证（每个任务完成后）

```
.venv/Scripts/python.exe scripts/panorama.py          # 跑通且输出正常快照
.venv/Scripts/python.exe scripts/panorama_html.py     # 跑通生成 web/panorama.html
.venv/Scripts/python.exe scripts/signal_compare.py    # 跑通输出报告
```

## 红线

- 不动 scripts/write_analysis.py、scripts/moa_review.py、run_panorama.bat、web/ 下的 js 和 html
- 不改判据数值
- 不改 panorama.py 快照输出的字段结构
- 完成后 git commit 改动的三个文件（panorama.py / panorama_html.py / signal_compare.py），commit message 简洁中文
