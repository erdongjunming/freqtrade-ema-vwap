#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 agent 分析快照写入 web/analysis.js(页面可动态加载的 JS 格式)。

输入: web/pending_analysis.json {"ts","reading","reasons","advice","source"}
输出: web/analysis.js = window.AGENT_ANALYSIS = {...};
流程: 哨兵/喊单 agent 用 write_file 写 pending json → terminal 跑本脚本。
"""
import json
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"
PENDING = WEB / "pending_analysis.json"
OUT = WEB / "analysis.js"


def main():
    if not PENDING.exists():
        print("no pending_analysis.json, skip")
        return
    data = json.loads(PENDING.read_text(encoding="utf-8"))
    js = "window.AGENT_ANALYSIS = " + json.dumps(data, ensure_ascii=False) + ";\n"
    OUT.write_text(js, encoding="utf-8")
    PENDING.unlink()
    print("analysis.js updated:", data.get("ts", ""), data.get("reading", ""))


if __name__ == "__main__":
    main()
