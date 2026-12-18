# BTC 永续采集与复盘

Windows 任务 `BTCGateArchive` 在当前用户登录、电脑运行且网络可用时每5分钟执行。无需开页面。只读 Gate 的 BTC_USDT 永续公开接口，不读取账户或下单。未恢复喊单哨兵。原桌面判据保持原样。

在项目根目录用 PowerShell 运行

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts\gate_archive.py --backfill
.\.venv\Scripts\python.exe -X utf8 scripts\gate_review.py '2026-12-15 16:00' '2026-12-15 20:45'
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s scripts -v
Get-ScheduledTaskInfo -TaskName BTCGateArchive
```

复盘输入北京时间、已结束的15分钟边界。结果在 user_data/gate_review_*.md 和同名 JSON。重跑同区间会刷新报告。可在任务计划程序停用 BTCGateArchive。自动回补仅覆盖接口最近窗口，5m线600根、OI 500桶、15m线300根、1h线360根、4h线150根、结算40笔。更久的缺口或接口失败可能无法补齐。

## 审计口径

`user_data/gate_archive.sqlite` 中 facts 按渠道及结束时间去重。event_time 是收盘或结算时刻，available_at 是本机收到响应的时刻，ingested_at 是入库批次时间。均为 Unix 秒。K线数组首项为开盘毫秒。revisions 追加保存后续修订。runs 记录失败原因。live 保留每个5分钟时段首次有效快照，event_time 为交易所 ticker 时刻。快照内 received 记录各通道接收时间。OI 在观察字段单列，缺失不影响三态。

实时样本按左闭右开时段统计，尚未部署时也计为无实时记录。实时反转率只计独立读数为反转确认的有效采样占比，连续多次出现会重复计入。回填不冲减实时缺失。历史研究按左开右闭的15分钟收盘点输出，量比采用前20根中位数。1h取300根已收盘预热。历史假破使用事件前已结束的小时线，生产 judge 原样按小时开盘时间筛选，可能包含同小时重叠数据。实时重放调用生产实现，报告不把历史研究当作现场读数。历史费率只列真实结算点，盘中缺失记未知。实际账户资金费须凭交易所账单核对。OI 变动只描述持仓变化。接口可能修订历史桶，研究采用最新值，实时重放保持原样。
