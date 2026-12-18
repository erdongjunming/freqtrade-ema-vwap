"""Offline Gate replay. No network calls or orders."""
import argparse
import json
import time
from gate_archive import (RULE, ROOT, STEP, audit, clock, database, inputs, observation,
                          p, parse, window)


def load(db,start,end):
    data={k:{} for k in (*STEP,'settled')}
    for kind,ts,payload in db.execute('SELECT channel,event_time,payload FROM facts WHERE event_time BETWEEN ? AND ?', (start-121*14400,end)):
        data[kind][ts-STEP.get(kind,0)] = json.loads(payload)
    for kind,ts,payload in db.execute('SELECT channel,event_time,payload FROM revisions WHERE event_time BETWEEN ? AND ? ORDER BY ingested_at', (start-121*14400,end)):
        data[kind][ts-STEP.get(kind,0)] = json.loads(payload)
    return data


def research(data,t):
    k=window(data,'15m',t,60)
    h=window(data,'1h',t//3600*3600,300)
    # panorama.vol_ratio and audit skip the in-progress last bar. No future values.
    d=inputs(k+[None],h,k[-1][4],None)
    d['vr1h']=p.vol_ratio(h+[None])
    checks=audit(d,closed=True)
    bg_end=t//14400*14400
    try:
        bg=p.background4h(window(data,'4h',bg_end,120))
    except KeyError:
        bg='缺数'
    return dict(event_time=t,source='历史收盘重算',close=d['price'],vr15=d['vr15'],vr1h=d['vr1h'],
                trend15=p.trend_line(k,'15m'),trend1h=p.trend_line(h,'1h'),h24=d['h24'],
                hour_close=t//3600*3600,background=bg,oi_price_obs=observation(data,t),**checks)


def funding_stats(samples,start,end):
    import math
    def side(t):
        x=samples.get(t)
        if x is None or not math.isfinite(x):
            return None
        return 1 if x>.0005 else -1 if x<-.0005 else 0
    result={}
    for sign,name in ((1,'正向'),(-1,'负向')):
        hits=edges=minutes=unknown=valid=0
        for t in range(start,end,300):
            cur,prev=side(t),side(t-300)
            valid+=cur is not None
            if cur!=sign:
                continue
            hits+=1
            if prev is None:
                unknown+=1
            elif prev!=sign:
                edges+=1
            elif t>start:
                minutes+=5
        result[name]=dict(valid=valid,hits=hits,edges=edges,minutes=minutes,unknown_start=unknown)
    return result


def report(db,start,end):
    if not start<end<=int(time.time()) or start%900 or end%900:
        raise ValueError('起止时间需为已完成的15分钟边界')
    data=load(db,start,end)
    live=db.execute('SELECT slot,event_time,ingested_at,payload FROM live WHERE slot>=? AND slot<? AND source="live" ORDER BY slot',(start,end)).fetchall()
    checks=[]
    prior=db.execute("SELECT payload FROM live WHERE slot=? AND source='live'",(start-300,)).fetchone()
    samples={start-300:json.loads(prior[0])['inputs']['funding']} if prior else {}
    for slot,t,at,payload in live:
        obj=json.loads(payload)
        ok=None
        if obj['rule']==RULE:
            ok=(p.judge(obj['inputs'])==(obj['reading'],obj['reasons']) and audit(obj['inputs'])['exhaustion']==obj['exhaustion'])
        samples[slot]=obj['inputs']['funding']
        checks.append(dict(slot=slot,event_time=t,ingested_at=at,reading=obj['reading'],match=ok,ticker_funding=samples[slot]))
    count=(end-start)//300
    hits=sum(row['reading']=='反转确认' for row in checks)
    stats=dict(expected=count,observed=len(live),missing=count-len(live),missing_rate=1-len(live)/count,
               reversal_rate=hits/len(live) if live else None,matched=sum(x['match'] is True for x in checks))
    stats['ticker_funding']=funding_stats(samples,start,end)
    rows: list[dict]=[]
    for t in range(start+900,end+1,900):
        try:
            row=research(data,t)
        except (KeyError,ValueError) as exc:
            row=dict(event_time=t,missing=str(exc))
        rows.append(row)
    settlement=[(clock(t),r[0]) for t,r in sorted(data['settled'].items()) if start<=t<end]
    oi=lambda t:data['oi'].get(t-300,[None])[0]
    def pct(x,y):
        return '缺数' if not x or not y else f'{y/x-1:+.2%}'
    def fmt(x):
        return '缺数' if x is None else f'{x:.3f}'
    def label(v):
        return {True:'是',False:'否',None:'未知'}[v]
    first=data['15m'].get(start,[None,None])[1]
    last=data['15m'].get(end-900,[None]*5)[4]
    complete=sum('missing' not in r for r in rows)
    events=[r['events'][-1] for r in rows if 'events' in r]
    down=sum(e['down'] and (e['ratio'] or 0)>1.5 for e in events if e['ratio'] is not None)
    lines=[f'# Gate BTC_USDT 永续复盘  {clock(start)} 至 {clock(end)} 北京时间', '',
           f'开盘 {first} → 收盘 {last}（{pct(first,last)}），OI {oi(start)} → {oi(end)}（{pct(oi(start),oi(end))}）。',
           f'实时采集 {len(live)}/{count}，缺失率 {stats["missing_rate"]:.2%}，同版重放一致 {stats["matched"]}/{len(live)}。实时反转率 '+('无样本' if not live else f'{hits/len(live):.2%}')+'。',
           f'收盘研究可算 {complete}/{len(rows)}，'+(f'可验证放量假破低事件 {down} 次，按事件去重。' if any(e['ratio'] is not None for e in events) else '放量假破低事件未知。'),
           'Gate 结算费率（区间左闭右开） '+('，'.join(f'{t} {r:+.5%}' for t,r in settlement) or '库内无记录')+'。',
           '历史结算费率不能替代盘中费率。下表只用截止收盘时已完成的K线。OI按结束于该时刻的5m桶取值。',
           '实时统计仅含本采集器当时成功保存的样本。回填不抵扣实时缺失。费率未知时不输出完整历史判定。','',
           '|收盘|价格|OI变化15m|15m量比|1h量比|1h结构|4h背景|放量假破低当根|高潮量|缩量逼高|假破未放量|费率极端|',
           '|---|---:|---:|---:|---:|---|---|---|---|---|---|---|']
    for r in rows:
        t=r['event_time']
        if 'missing' in r:
            lines.append(f'|{clock(t)}|缺数 {r["missing"]}|')
            continue
        e=r['events'][-1]
        f=r['exhaustion']
        cols=[clock(t)[11:],str(r['close']),pct(oi(t-900),oi(t)),fmt(r['vr15']),fmt(r['vr1h']),r['trend1h'][0],r['background'],label(None if e['ratio'] is None else e['down'] and e['ratio']>1.5)]
        lines.append('|'+'|'.join(cols+[label(f[key]) for key in ('volume','near_high','weak_reclaim','funding')])+'|')
    lines.extend(['','## 盘中费率 funding_rate','只对相邻有效5分钟快照计入越界。同侧连续超限的相邻间隔用于估计时长，跨缺口不累计。'])
    for name,v in stats['ticker_funding'].items():
        lines.append(f"- {name}超阈值 {v['hits']}/{v['valid']}，越界 {v['edges']} 次，连续观测 {v['minutes']} 分钟，首见或恢复时已超限 {v['unknown_start']} 次" if v['valid'] else f'- {name}无样本，状态未知')
    cutoff=db.execute('SELECT max(ingested_at) FROM runs').fetchone()[0]
    if cutoff:
        lines.insert(2,'采用截至 '+clock(cutoff)+' 已采集的最新修订值。实时重放仅用原始快照。')
    doc=dict(start=start,end=end,timezone='UTC+08',archive_cutoff=cutoff,rule=RULE,live=checks,stats=stats,research=rows,settlements=settlement)
    return '\n'.join(lines)+'\n',doc


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('start',type=parse)
    parser.add_argument('end',type=parse)
    args=parser.parse_args()
    text,result=report(database(),args.start,args.end)
    stem=ROOT/('gate_review_'+clock(args.start).replace('-','').replace(' ','_').replace(':','')+'_'+str(args.end))
    stem.with_suffix('.md').write_text(text,encoding='utf-8')
    stem.with_suffix('.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(stem.with_suffix('.md'))
    print('\n'.join(text.splitlines()[:6]))
    print(text.splitlines()[-1])
