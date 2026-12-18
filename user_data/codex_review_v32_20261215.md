# v3.2 独立审查报告（2026-12-15）

## 结论摘要

v3.2 的 OI×价格观察行已能按 5m 桶键生成三个非嵌套窗口；四态只写入快照/页面观察字段，没有进入 `judge()` 或 `judgeRT()`。审查修复了两端持平阈值不一致、重复/非有限端点可生成伪状态，以及 5m K 线请求失败后页面沿用旧观察值的问题。另将两端未列入 v3.2 说明的 `judge()` 近六根 K 线遍历范围恢复为提交基线。

Gate `contract_stats.time` 与 5m candle `t` 的桶内时点语义仍无法由本轮观察确证；依任务要求未推测性调整配对口径。实时样本中的时间戳相同，只能证明返回记录的桶键对齐。

## Findings

| 文件:行 | 问题 | 处置 | 证据 |
|---|---|---|---|
| `scripts/panorama.py:191`; `scripts/panorama_html.py:442` | Python 原用 `round(pct, 6) == 0`，JS 用 `abs(pct) < 1e-6`；例如 `0.75e-6%` 两端可能分别判为持平与方向态。 | 已修：Python 改用与 JS、巡盘日志规格一致的绝对阈值。 | 两端合成测试以 OI 变化 `0.75e-6%` 均得到「持平」。 |
| `scripts/panorama.py:204-245`; `scripts/panorama_html.py:409-448` | 重复时间戳原被字典后写覆盖；同一桶的结果会依输入顺序改变。若最新桶重复且被简单去重，T 还可能倒退到更旧桶。 | 已修：重复值端点视为缺数；T 从原始已完成 OI 时间戳选取，坏值或重复不会让 T 回退；无效/非有限数值返回缺数。 | 合成乱序、重复价格桶、重复最新 OI 桶、NaN 与缺值均通过，重复端点对应窗口为「缺数」。 |
| `scripts/panorama_html.py:461-464` | `fetchK5()` 失败或返回空数组时原逻辑保留上一次的 K 线，页面会把旧价与新 OI 拼成当前观察。 | 已修：失败和空响应清空 `curK5` 并刷新观察；该请求有独立 catch，不改变主判定请求链。 | `--fast` 和完整 HTML 生成均成功；JS 边界函数测试通过。 |
| `scripts/panorama.py:60`; `scripts/panorama_html.py:366` | 工作树曾把近六根遍历从基线的 `n-6..n` 改成 `n-7..n-1`，移动了判定使用的 K 线窗口，任务书没有授权改判据输入。 | 已修：恢复两端基线遍历范围；本轮不改阈值、判定分支或顺序。 | 与 `HEAD` 中两个函数的窗口相同；Python/JS 同输入增删 OI 字段的输出一致。 |
| `scripts/panorama.py:197-245`; `scripts/panorama_html.py:407-448`; Gate `contract_stats` / `candlesticks` 实时端点 | 文档和本轮实时数据没有确证 `contract_stats.time` 是统计桶起点、终点还是采样时点；仅凭它与 candle `t` 相同不能证明 OI 值对应同桶收盘。可能存在桶内时点偏差。 | 未改：按任务要求保留当前桶键匹配并记录为未决风险，待 Gate 对该字段的正式时点语义或独立带时采样证据确认。 | 实测（2026-12-15 02:06 CST / 2026-12-14 18:06 UTC）：stats 时间为 17:50、17:55、18:00 UTC；5m candles 同时返回 17:50、17:55、18:00、18:05 UTC，字段分别含 `t` 与 `c`。最新 stats 与已完成 candle 桶键重合；API 响应未证明统计值的桶内取样时刻。 |
| `scripts/panorama.py:152-165`; `scripts/panorama.py:268-269`; `scripts/panorama_html.py:26` | 顺手核查 `oi_ts` 类型和保留的 `fetch_oi()`。 | 不改：API 实测 `time` 是数值秒；序列解析显式转成整数，JSON 历史仍保存整数秒。`fetch_oi()` 保留原签名并代理到序列函数；HTML 的旧 import 未使用但不影响执行。 | 最新历史行 `oi_ts_type=int`；两次 CLI 快照均正常完成。 |
| `巡盘日志.md:28-33`; `scripts/panorama.py:248-256`; `scripts/panorama_html.py:131,152` | 文档窗口、观察标签/字段名及展示说明需与实现一致。 | 不改：窗口端点、`oi_price_obs` 三个窗口字段、`#oiPxObs`、恐贪卡说明与实现一致；原快照九行仍在，新增观察行作为末行。 | 实际快照输出包含原九行和第十行；页面检查确认观察节点、恐贪 label 和占位替换。 |

## 实际验收输出摘录

### 实时快照

`.venv/Scripts/python.exe scripts/panorama.py`（2026-12-15 02:20 CST，退出码 0）：

```text
快照 2026-12-15 02:20 CST
价格 46,564 | 24h 高 48,042 / 低 46,444
1h 空(C=46,564 E20=47,048 E50=47,360) | 15m 空(C=46,564 E20=46,776 E50=46,952)
背景: 4h 空
量比: 1h x1.37 | 15m x1.15
funding +0.0081% | OI 6.90亿张(环比 -0.07%) (5m)
关键位: 上 47,048(E20) / 47,360(E50) / 48,042(24h高) | 下 46,444(24h低)
初筛: 逼近24h低
判定: 衰竭警告 | 假突破24h低后收回; 收回未放量,警惕反手
观察: OI×价格四态(非开仓依据) | 5m 减仓上涨(OI-0.01%/价+0.13%) | 前25m 增仓下跌(OI+0.74%/价-0.47%) | 前90m 增仓下跌(OI+1.04%/价-0.97%)
```

### HTML

- `.venv/Scripts/python.exe scripts/panorama_html.py`：退出码 0，输出 `OK web/panorama.html | price 46,546 | 衰竭警告`；生成检查通过，`#oiPxObs` 存在、`__OIPXOBS__` 已替换，恐贪 label 文案存在。
- `.venv/Scripts/python.exe scripts/panorama_html.py --fast`：退出码 0，输出 `OK web/panorama.html | price -- | 启动中`；占位被「观察: OI×价格四态(非开仓依据) | 等待数据…」替换。随后重新运行全量模式，最终页面保留实时数据版本。

### 合成边界与回归

```text
PASS: four states; flat at 0.75e-6%; missing/zero/NaN/duplicate/incomplete T; unordered input; 25 buckets and <25 fallback; judge OI isolation; suffixes
PASS: judgeRT OI isolation; JS four states/flat tolerance/duplicate T/suffix strings
PASS: 25个连续桶覆盖5m/25m/90m，均按非嵌套端点计算；重复桶缺数
```

`.venv/Scripts/python.exe -m py_compile scripts/panorama.py scripts/panorama_html.py` 与 `git diff --check` 均通过。合成测试在临时 `python -c` / Node 命令中执行，没有落测试文件。

## 遗留风险

- Gate stats 时间和值的桶内语义待官方字段说明或独立同步采样确认；当前报告不把桶键相等提升为语义证明。
- `panorama_history.jsonl` 相对 HEAD 共 55 行新增、0 行删除；其中已有工作树新增为 53 行，本轮两次按验收运行 `panorama.py` 各追加一行，历史行未改写。
- `scripts/panorama_html.py` 的同一工作树差异还含 v3.2 清单未列出的北京时间分时基准/同步状态、哨兵时间标注改动；本轮未修改这些范围外内容。`CODEX_TASK.md`、`web/analysis.js`、`web/news.js`、`user_data/roundtable_20261215.md` 及手动交易日志均未由本轮编辑。
