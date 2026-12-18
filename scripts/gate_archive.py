"""Gate BTC_USDT public data only. All database times are Unix seconds."""
import argparse
import hashlib
import json
import math
import sqlite3
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
import panorama as p

ROOT = p.BASE / 'user_data'
DB = ROOT / 'gate_archive.sqlite'
STEP = {'5m':300, '15m':900, '1h':3600, '4h':14400, 'oi':300}
WINDOW = {'5m':30, '15m':60, '1h':300, '4h':120, 'oi':30}
RULE = hashlib.sha256(Path(p.__file__).read_bytes()).hexdigest()


def clock(t):
    return datetime.fromtimestamp(t,p.CST).strftime('%Y-%m-%d %H:%M')


def parse(text):
    dt = datetime.strptime(text,'%Y-%m-%d %H:%M').replace(tzinfo=p.CST)
    if dt.minute % 15:
        raise ValueError('请对齐15分钟整点')
    return int(dt.timestamp())


def database(path=DB):
    db = sqlite3.connect(path, timeout=30)
    db.executescript('''CREATE TABLE IF NOT EXISTS facts(
    channel TEXT,event_time INTEGER,available_at INTEGER,ingested_at INTEGER,
    source TEXT,payload TEXT,PRIMARY KEY(channel,event_time));
    CREATE TABLE IF NOT EXISTS live(slot INTEGER PRIMARY KEY,event_time INTEGER,
    ingested_at INTEGER,source TEXT,payload TEXT);
    CREATE TABLE IF NOT EXISTS revisions(channel TEXT,event_time INTEGER,available_at INTEGER,
    ingested_at INTEGER,source TEXT,payload TEXT,PRIMARY KEY(channel,event_time,ingested_at));
    CREATE TABLE IF NOT EXISTS runs(ingested_at INTEGER,errors TEXT);''')
    return db


def fetch(kind,limit):
    params = {'contract':p.CONTRACT,'limit':limit}
    if kind in STEP:
        endpoint = 'contract_stats' if kind=='oi' else 'candlesticks'
        params['interval'] = '5m' if kind=='oi' else kind
    elif kind=='settled':
        endpoint = 'funding_rate'
    else:
        endpoint = 'tickers'
        del params['limit']
    with requests.Session() as session:
        session.mount('https://',HTTPAdapter(max_retries=2))
        resp = session.get('https://api.gateio.ws/api/v4/futures/usdt/'+endpoint,
                           params=params,timeout=(5,12))
        resp.raise_for_status()
        rows = resp.json()
    if not rows or not isinstance(rows,list):
        raise ValueError('empty response')
    data = {}
    for r in rows:
        if kind=='ticker':
            if r['contract']!=p.CONTRACT:
                raise ValueError('contract')
            t = int(r['cur_time'])//1000
            value = [float(r['last']),float(r['funding_rate'])]
        elif kind=='settled':
            t,value = int(r['t']),[float(r['r'])]
        elif kind=='oi':
            t,value = int(r['time']),[int(r['open_interest'])]
            if value[0]<=0:
                raise ValueError('OI')
        else:
            t = int(r['t'])
            value = [t*1000]+[float(r[k]) for k in 'ohlcv']
            _,o,h,l,c,v = value
            if not (0<l<=min(o,c)<=max(o,c)<=h and v>=0):
                raise ValueError('OHLCV')
        if t%STEP.get(kind,1) or not all(map(math.isfinite,value)) or data.get(t,value)!=value:
            raise ValueError(f'invalid or conflicting {kind} {t}')
        data[t] = value
    return data,int(time.time())


def window(data,kind,end,n):
    step = STEP[kind]
    return [data[kind][t] for t in range(end-n*step,end,step)]


def inputs(k15,hour,price,fr):
    _,a,b = p.trend_line(hour,'1h')
    return dict(k15=k15,k1h=hour,price=price,h24=max(x[2] for x in hour[-24:]),
                l24=min(x[3] for x in hour[-24:]),e20_1h=a,e50_1h=b,
                vr15=p.vol_ratio(k15),vr1h=p.vol_ratio(hour),funding=fr)


def audit(d,closed=False):
    # Preserve the production anchor for live audit. In research exclude overlapping hours.
    events=[]
    for i in range(len(d['k15'])-7,len(d['k15'])-1):
        t,_,high,low,close,v=d['k15'][i]
        prior=[x for x in d['k1h'] if (x[0]+3600000<=t if closed else x[0]<t)][-24:]
        if len(prior)!=24:
            raise ValueError('anchor missing')
        lo,hi=min(x[3] for x in prior),max(x[2] for x in prior)
        base=statistics.median(x[5] for x in d['k15'][i-20:i])
        events.append(dict(open_time=t//1000,closed=True,lo=lo,hi=hi,
                           down=low<lo<close,up=high>hi>close,ratio=v/base if base else None))
    fb=[x for x in events if x['down'] or x['up']]
    strong=any(x['ratio'] is not None and x['ratio']>1.5 for x in fb)
    vr,fr=d['vr1h'],d['funding']
    flags=dict(volume=None if vr is None else vr>2.5,
               near_high=None if vr is None else d['price']>=d['h24']*.995 and vr<.8,
               funding=None if fr is None else abs(fr)>.0005,
               weak_reclaim=None if any(x['ratio'] is None for x in fb) else bool(fb) and not strong)
    return dict(events=events,exhaustion=flags,reversal=strong if flags['weak_reclaim'] is not None else None)


def observation(data,end):
    t=end-300
    keys=[t-i for i in (0,300,1800,7200)]
    oi=[(k,data['oi'][k][0]) for k in keys if k in data['oi']]
    px=[(k,data['5m'][k][4]) for k in keys if k in data['5m']]
    obs=p.oi_price_obs(oi if t in data['oi'] else [],px,end)
    for name,a,b in p._OBS_WINDOWS:
        obs[name].update(start=t-a,end=t-b)
    return obs


def live_record(data,received,slot):
    t=max(data['ticker'])
    if t//300!=slot//300 or max(received.values())>=slot+300:
        raise ValueError('crossed 5m boundary or stale ticker')
    price,fr=data['ticker'][t]
    ks={k:window(data,k,slot//STEP[k]*STEP[k]+STEP[k],WINDOW[k]) for k in ('15m','1h','4h')}
    d=inputs(ks['15m'],ks['1h'],price,fr)
    checks=audit(d)
    if None in checks['exhaustion'].values() or d['vr15'] is None:
        raise ValueError('volume baseline missing')
    reading,reasons=p.judge(d)
    return t,dict(rule=RULE,received=received,inputs=d,**checks,reading=reading,reasons=reasons,
                  trend15=p.trend_line(ks['15m'],'15m'),k4h=ks['4h'],background=p.background4h(ks['4h']),
                  funding_time=t,oi_price_obs=observation(data,slot))


def collect(db,history=False):
    now=int(time.time())
    slot=now//300*300
    limits={'5m':600,'15m':300,'1h':360,'4h':150,'oi':500,'settled':40}
    if not history:
        limits.update(ticker=1)
    data,received,errors={k:{} for k in STEP},{},{}
    with ThreadPoolExecutor(max_workers=7) as pool:
        jobs={k:pool.submit(fetch,k,n) for k,n in limits.items()}
        for k,job in jobs.items():
            try:
                data[k],received[k]=job.result()
            except Exception as exc:
                errors[k]=str(exc)
    stamp=int(time.time())
    with db:
        for k,rows in data.items():
            if k=='ticker':
                continue
            for t,value in rows.items():
                event=t+STEP.get(k,0)
                if event>slot:
                    continue
                src='live' if not history and event==slot and stamp<slot+300 else 'backfill'
                raw=json.dumps(value)
                added=db.execute('INSERT OR IGNORE INTO facts VALUES(?,?,?,?,?,?)',
                                 (k,event,received[k],stamp,src,raw)).rowcount
                if not added:
                    prev=db.execute('SELECT payload,available_at FROM revisions WHERE channel=? AND event_time=? ORDER BY ingested_at DESC LIMIT 1',(k,event)).fetchone()
                    if not prev:
                        prev=db.execute('SELECT payload,available_at FROM facts WHERE channel=? AND event_time=?',(k,event)).fetchone()
                    if prev[0]!=raw and received[k]>prev[1]:
                        db.execute('INSERT OR IGNORE INTO revisions VALUES(?,?,?,?,?,?)',
                                   (k,event,received[k],stamp,'revision',raw))
        if not history:
            try:
                t,obj=live_record(data,received,slot)
                db.execute('INSERT OR IGNORE INTO live VALUES(?,?,?,?,?)',
                           (slot,t,stamp,'live',json.dumps(obj,ensure_ascii=False)))
            except (KeyError,ValueError,IndexError) as exc:
                errors['live']=str(exc)
        for k in STEP:
            last=slot//STEP[k]*STEP[k]-STEP[k]
            if last not in data[k]:
                errors.setdefault(k,'latest closed bucket unavailable')
        db.execute('INSERT INTO runs VALUES(?,?)',(stamp,json.dumps(errors)))
    try:
        print(clock(stamp),{k:len(v) for k,v in data.items()},'errors',errors)
    except Exception:
        pass  # pythonw 下 stdout 为 None，print 会抛 AttributeError
    return errors


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--backfill',action='store_true')
    args=parser.parse_args()
    sys.exit(bool(collect(database(),args.backfill)))
