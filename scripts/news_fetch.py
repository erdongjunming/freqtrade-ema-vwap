# -*- coding: utf-8 -*-
"""抓取币圈 + 美股新闻 RSS，生成 web/news.js 快照。

页面 file:// 不能 fetch 无 CORS 的 RSS，只能 script 标签加载本地 JS——
与 analysis.js 同一机制。cronjob「新闻抓取」每 20 分钟跑一次。

输出格式（web/news.js）:
window.BTC_NEWS = {
  "updated": "2026-11-29T15:30:00+08:00",
  "crypto": [{"title": "...", "link": "...", "time": "11-29 22:10"}, ...],
  "stocks": [{"title": "...", "link": "...", "time": "11-29 21:45"}, ...]
};
"""
import json
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

import requests

SOURCES = {
    "crypto": [
        ("Cointelegraph", "https://cointelegraph.com/rss", 10),
        ("Decrypt", "https://decrypt.co/feed", 5),
    ],
    "stocks": [
        ("MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_marketpulse", 8),
    ],
}
OUT = "web/news.js"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
CST = timezone(timedelta(hours=8))


def clean_title(t):
    t = re.sub(r"<[^>]+>", "", t or "").strip()
    return t


def parse_feed(xml_text, max_items):
    """RSS -> [{title, link, time}]，time 为北京时间 MM-DD HH:MM。"""
    root = ET.fromstring(xml_text)
    items = []
    for item in root.iter("item"):
        title = clean_title(item.findtext("title"))
        link = (item.findtext("link") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        if not title or not link:
            continue
        tstr = ""
        if pub:
            for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S GMT"):
                try:
                    if fmt.endswith("GMT"):
                        dt = datetime.strptime(pub, fmt).replace(tzinfo=timezone.utc)
                    else:
                        dt = datetime.strptime(pub, fmt)
                    dt = dt.astimezone(CST)
                    tstr = dt.strftime("%m-%d %H:%M")
                    break
                except ValueError:
                    continue
            if not tstr:
                tstr = pub[:16]
        items.append({"title": title, "link": link, "time": tstr})
        if len(items) >= max_items:
            break
    return items


def fetch_feed(name, url, max_items):
    try:
        r = requests.get(url, timeout=15, headers={"User-Agent": UA})
        r.raise_for_status()
        return name, parse_feed(r.text, max_items)
    except Exception as e:
        print(f"  [fail] {name}: {e}", file=sys.stderr)
        return name, []


def main():
    now = datetime.now(CST)
    print(f"news_fetch {now.strftime('%Y-%m-%d %H:%M:%S')}")
    out = {"updated": now.isoformat(), "crypto": [], "stocks": []}

    for kind, srcs in SOURCES.items():
        rows = []
        for name, url, n in srcs:
            _, items = fetch_feed(name, url, n)
            print(f"  {kind:6s} {name}: {len(items)} items")
            rows.extend(items)
        # 按时间倒序，去重(按标题)，限总量
        seen, uniq = set(), []
        for it in sorted(rows, key=lambda x: x["time"], reverse=True):
            if it["title"] not in seen:
                seen.add(it["title"])
                uniq.append(it)
        out[kind] = uniq[:12]

    body = "window.BTC_NEWS = " + json.dumps(out, ensure_ascii=False) + ";"
    # 防 </script> 注入：JSON 内合法转义 \/，不影响解析
    body = body.replace("</", "<\\/")
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(body + "\n")
    print(f"  wrote {OUT} (crypto={len(out['crypto'])}, stocks={len(out['stocks'])})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
