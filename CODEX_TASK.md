# CODEX_TASK：v3.2 审查与修正（2026-12-15）

Hermes 已把 2026-12-15 群聊结论 + MoA 评审规格（参考 `D:\Hermes Agent\home\cache\scratch\btc-v32-spec-final.txt`，可读）落成 v3.2 改动，**全部在工作树、未 commit**（`git diff` 可看全量）。
你的任务：**独立审查这些改动，发现问题就直接修**，最后出报告。

## 本轮改了什么
- `scripts/panorama.py`：新增 `fetch_oi_series(limit=30)`、`_obs_state`、`oi_price_obs`、`oi_price_obs_line`（+`import time`）；`fetch_oi` 改走 series 取末条（签名不变）；main() 加 5m K线 fetch(limit=30)、obs 计算；快照新增第 10 行 `观察: OI×价格四态(非开仓依据) | 5m … | 前25m … | 前90m …`；snap 新增 `oi_price_obs` 字段；`judge()` 两处 reason 文案追加后缀 + 入口白名单注释
- `scripts/panorama_html.py`：import 新函数；`.obs` CSS + `#oiPxObs` div（`__OIPXOBS__` 占位）；JS 新增 `oiPriceObs/oiPriceObsText/renderObs/fetchK5`；`updAll()` stats limit 2→30 并调用 `renderObs()`；`judgeRT()` 文案追加后缀 + 注释；恐贪卡 label 追加说明；non-fast 分支算 `obs_line`、fast 分支给占位文案
- `巡盘日志.md`：v3.2 段 + 顶部「打开/刷新页面即判断」说明（另：哨兵 cron 已 paused）

## 红线（违反即作废）
- **不改判据阈值/分支/顺序**：量比 2.5 / 1.5 / 0.8 / 0.995、funding 0.0005、近 6 根 15m、前 20 根中位数、EMA 20/50、1h K 线 300 根、1h C>E20>E50 排列
- 不改快照**原有 9 行**的格式与字段口径（只许新增观察行/新字段）
- OI×价格四态只能观察：不进 `judge()`/`judgeRT()` 的判定输入输出、不设「去杠杆提示」、不做收益升级；判定输入禁止出现 OI
- 不动 `scripts/write_analysis.py`、`web/analysis.js`、`web/news.js`、`scripts/news_fetch.py`、`手动交易日志.md`、`user_data/judge_*.md`
- 不改写 `user_data/panorama_history.jsonl` 的历史行（实跑 append 新行 OK）；不动 `user_data/roundtable_20261215.md`
- 不 commit、不 push；不改 `CODEX_TASK.md`

## 审查要点（逐项实测，别只读代码）
1. **窗口口径**：T=最新已完成 5m 桶；W5 T-300→T；W25 T-1800→T-300；W90 T-7200→T-1800；桶键=桶起点秒（t%300==0）；仅已完成桶（t+300<=now）。请核实 **Gate `contract_stats` 的 `time` 与 `open_interest` 的时点语义**，以及 5m K 线 `t`(开盘) 与 `close`(该桶收盘) 的时点语义——按桶键把两者配对是否存在半根错位？若有确凿证据再给最小修正并写明口径注释；**不确定就只写进报告，不要猜着改**。
2. **Python/JS 两端同口径**：端点偏移、缺数/持平判定（py `round(x,6)==0` vs JS `Math.abs(x)<1e-6`）、T 的取法（py `now.timestamp()` vs JS `Date.now()`）、缺数显示文案。
3. **健壮性**：stats/5m K线 少字段、乱序、少桶（<25 个）、重复桶 → 不崩、退化为缺数；JS `fetchK5` 失败不阻塞主判定；`__OIPXOBS__` 在 `--fast` 与全量分支都被替换；HTML 注入安全（html.escape）。
4. **文案一致性**：py vs JS 两条后缀逐字一致（`1h高潮量(量比 %.1f > 2.5)·时段相关·勿追(非转势)` / `费率极端(%.3f%%)·82天0触发·未检验`）；恐贪 label 文案。
5. **隔离验证**：同一 judge 输入，加/不加 `oi`/`oi_price_obs` 字段输出逐字一致；judgeRT 同理（JS 侧检查+说明）。
6. `巡盘日志.md` v3.2 段是否与实现一致（窗口、标签集合、字段名）。
7. 顺手核实并记录（不一定要改）：`oi_ts` 类型从 API 原值变成 int 是否有影响；`fetch_oi()` 保留但 panorama_html 已不用（import 仍在，无害？）。

## 验收（必须真跑，贴实际输出）
- `.venv/Scripts/python.exe scripts/panorama.py` → 原 9 行格式没变 + 出现第 10 行观察行
- `.venv/Scripts/python.exe scripts/panorama_html.py` → 生成 `web/panorama.html`；grep `#oiPxObs` 且占位已替换；再跑 `--fast` 不报错
- 合成数据边界测试（临时 `python -c`，不落文件）：四态全覆盖 / 持平 / 缺数 / 乱序 / 重复桶
- 零回归：同输入 judge() 有无 OI 字段结果一致
- 若改了代码：重跑上述

## 交付
- 报告写 `user_data/codex_review_v32_20261215.md`：结论摘要 → findings 表（文件:行 | 问题 | 处置(已修/不改+原因) | 证据）→ 实际跑出的验收输出摘录 → 遗留风险
- 最后一条消息给 3-6 行摘要（修了什么、没改什么、验收结果）
