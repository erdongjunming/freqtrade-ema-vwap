A. v3.2 只加一行隔离观察:OI×价格四态(非嵌套5m/前25m/前90m),不进判定;判据/风控不动;零值「持平」缺数单列

B1 OI×价格观察行
- 取数: stats 5m limit 2→30(末条环比不变;py 返列表);另增 5m K线 limit=30 取价。转秒,桶键 floor(ts/300)*300,仅完成桶匹配
- 窗口: T=最新完成桶。W5:T-300→T;W25:T-1800→T-300;W90:T-7200→T-1800。pct=(末/初-1)*100;初值缺/≤0/时间不符→缺数;任一轴 round(pct,6)==0→持平;否则增仓上涨/增仓下跌/减仓上涨/减仓下跌。
- 快照新增末行: 观察: OI×价格四态(非开仓依据) | 5m {L} | 前25m {L} | 前90m {L}。snap 新增 oi_price_obs={"5m"/"25m"/"90m":{label,oi_pct,px_pct}}。
- 页面: stats limit→30;5m K线独立 fetch+catch(不进主链),失败→缺数。curOiTs 后纯函数 oiPriceObs(stats,k5),不入 judgeRT;#r-reasons 后加 #oiPxObs 灰字,文案同py。每轮重拉可行

B2 文案降级(阈值/分支不动)
- 量比: "1h高潮量(量比 %.1f > 2.5)"尾加·时段相关·勿追(非转势)(JS L382同);funding: "费率极端(%.3f%%)"尾加·82天0触发·未检验(JS L384同)
- 恐贪卡 label 尾加(只测热度不测方向·不作方向依据)
- 巡盘日志.md 同步(文案+口径+隔离)

B3 隔离
- judge/judgeRT 入参维持现状;禁 oi/oi_chg/oi_price_obs/fng
- 两端注释: # v3.2 判定不读OI,观察行禁入判定/开仓;oi_price_obs 只写快照与 #oiPxObs;初筛OI剧变保留

C 被否/修正
- qwen 嵌套窗→否
- kimi 去杠杆/删OI剧变/省5m K线→否
- zhipu 15m拼5m/limit100/挂紫卡→否
- gpt 零值「不可判」→持平
- ≥30样本收益升级→否

D 验收
1. curl 实测 stats 字段;跑 panorama.py: 原9行不变+新观察行,hist 含 oi_price_obs
2. 页面加载+60s 判定同py;#oiPxObs 含「非开仓依据」;OI 请求失败→缺数
3. 边界/零回归: 复算端点δ与标签,乱序/重复一致;缺端点/初值≤0/δ=0→缺数/缺数/持平;同夹具回放 v3.1/v3.2 读数理由逐字一致(仅B2后缀);换 OI 序列判定不变;缺数率<5%
