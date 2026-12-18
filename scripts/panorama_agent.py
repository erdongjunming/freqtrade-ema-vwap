"""Loopback-only BTC dashboard with on-demand Codex / Hermes analysis."""
import json
import math
import os
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import tomllib

ROOT = Path(__file__).resolve().parents[1]
HOST, PORT = "127.0.0.1", 18769
ASSETS = {"panorama.html": "text/html", "news.js": "application/javascript",
          "lightweight-charts.standalone.production.js": "application/javascript"}
READINGS = ("延续(多)", "延续(空)", "衰竭警告", "冲突:反转确认+衰竭警告", "反转确认", "垃圾时间")
NUMBERS = {"price", "h24", "l24", "vr1h", "vr15", "funding", "e20", "e50", "e20_4h", "e50_4h"}
FIELDS = ("reading", "reasons", "advice")
SLOTS = threading.BoundedSemaphore(3)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def analyze(data, run):
    if not isinstance(data, dict) or data.keys() != NUMBERS | {"reading"} or data["reading"] not in READINGS:
        raise ValueError("Invalid snapshot")
    for key in NUMBERS:
        v = data[key]
        if type(v) not in (int, float) or not -1e10 < v < 1e10 or not math.isfinite(v):
            raise ValueError(key)
        if key != "funding" and (v < 0 or (v == 0 and key not in ("vr1h", "vr15"))):
            raise ValueError(key)
    if data["l24"] > data["h24"]:
        raise ValueError("Invalid range")
    ts = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
    prompt = (
        "仅依据下列 Gate BTC_USDT 永续快照做简短中文分析。不要调用工具或执行交易。"
        "price 为最新15分钟K线现价，h24/l24 为最近24根小时线高低，vr1h/vr15 为已收盘1小时/15分钟量比（相对前20根成交量中位数），"
        "funding 为费率小数，e20/e50 为1小时EMA，_4h 为4小时EMA，均含未收盘K线，"
        "不可声称已经收盘确认。reading 为页面规则读数。只输出一个JSON对象，三个字段都是字符串。"
        "reading 从以下读数中选一个：" + "、".join(READINGS) +
        "。reasons 用两句结合实际数字解释结构与量能，advice 用一句写出观察条件和失效风险。"
        "不要添加Markdown或编造数据。\n" + json.dumps(data, ensure_ascii=False)
    )
    for source in ("Codex", "Hermes"):
        try:
            result = json.loads(run(source, prompt))
            if (isinstance(result, dict) and result.get("reading") in READINGS
                    and all(isinstance(result.get(k), str) and 0 < len(result[k].strip()) <= 500 for k in FIELDS)):
                return dict(source=source, ts=ts, price=data["price"],
                            **{k: result[k].strip() for k in FIELDS})
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, RecursionError):
            continue
    raise RuntimeError("Agents unavailable")


def codex_command(output):
    base = Path(os.environ.get("APPDATA", "")) / "npm/node_modules/@openai/codex/node_modules"
    exe = base / "@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe"
    config = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "config.toml"
    servers = tomllib.loads(config.read_text(encoding="utf-8-sig")).get("mcp_servers", {}) if config.exists() else {}
    cmd = [str(exe) if exe.exists() else "codex.exe", "exec", "--ephemeral",
           "--skip-git-repo-check", "--sandbox", "read-only", "-c", 'model_reasoning_effort="low"',
           "-c", "notify=[]", "-c", 'web_search="disabled"']
    for feature in ("hooks", "memories", "shell_tool", "apps", "plugins"):
        cmd.extend(["-c", f"features.{feature}=false"])
    for name in servers:
        cmd.extend(["-c", f"mcp_servers.{name}.enabled=false"])
    return cmd + ["-o", str(output), "-"]


def hermes_worker(output):
    from run_agent import AIAgent
    agent = AIAgent(provider="deepseek", base_url="https://api.deepseek.com/v1",
                    model="deepseek-flash", api_key=os.environ["DEEPSEEK_API_KEY"],
                    enabled_toolsets=[], skip_context_files=True, skip_memory=True,
                    skip_background_review=True, quiet_mode=True, max_iterations=1,
                    reasoning_config={"enabled": False})
    if agent.tools:
        raise RuntimeError("Unexpected tools")
    result = agent.run_conversation(sys.stdin.read())
    if result.get("completed") and not result.get("error"):
        output.write_text(result["final_response"], encoding="utf8")


def run_agent(source, prompt):
    with tempfile.TemporaryDirectory(prefix="btc-analysis-") as tmp:
        output = Path(tmp) / "answer.txt"
        env = os.environ.copy()
        if source == "Codex":
            cmd = codex_command(output)
            timeout = 45
        else:
            home = Path(r"E:\hermes agent\hermes-agent")
            env.update(PYTHONPATH=str(home), HERMES_HOME=r"D:\Hermes Agent\home")
            if not env.get("DEEPSEEK_API_KEY"):
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                    env["DEEPSEEK_API_KEY"] = winreg.QueryValueEx(key, "DEEPSEEK_API_KEY")[0]
            cmd = [str(home / "venv/Scripts/python.exe"), "-X", "utf8",
                   str(Path(__file__).resolve()), "--hermes", str(output)]
            timeout = 65
        subprocess.run(cmd, input=prompt.encode(), env=env, cwd=tmp, timeout=timeout,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=NO_WINDOW, check=True)
        return output.read_text(encoding="utf8").strip()


class Dashboard(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        pass

    def reply(self, status, body=b"{}", mime="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    @property
    def host(self):
        return f"{HOST}:{self.server.server_port}"

    def do_GET(self):
        if self.headers.get("Host") != self.host:
            return self.reply(403)
        name = self.path.partition("?")[0][1:]
        if name == "health":
            return self.reply(200, b'{"app":"btc-panorama"}')
        if name not in ASSETS:
            return self.reply(404)
        try:
            content = (ROOT / "web" / name).read_bytes()
        except OSError:
            return self.reply(404)
        self.reply(200, content, ASSETS[name])

    def do_POST(self):
        if self.path != "/api/analysis":
            return self.reply(404)
        if self.headers.get("Host") != self.host or self.headers.get("Origin") != "http://" + self.host:
            return self.reply(403)
        if self.headers.get_content_type() != "application/json":
            return self.reply(415)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 2048:
                return self.reply(413)
            data = json.loads(self.rfile.read(size))
            if not SLOTS.acquire(blocking=False):
                return self.reply(429)
            try:
                result = analyze(data, run_agent)
            finally:
                SLOTS.release()
        except (ValueError, RecursionError):
            return self.reply(400)
        except RuntimeError:
            return self.reply(502)
        self.reply(200, json.dumps(result).encode())


def ready():
    conn = HTTPConnection(HOST, PORT, timeout=0.5)
    try:
        conn.request("GET", "/health")
        response = conn.getresponse()
        return response.status == 200 and response.read(128) == b'{"app":"btc-panorama"}'
    except (OSError, HTTPException):
        return False
    finally:
        conn.close()


def ensure_server():
    if ready():
        return
    subprocess.Popen([str(Path(sys.executable).with_name("pythonw.exe")), str(Path(__file__).resolve()), "--serve"],
                     cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    for _ in range(50):
        time.sleep(.1)
        if ready():
            return
    raise SystemExit(f"BTC dashboard unavailable on {HOST}:{PORT}")


if __name__ == "__main__":
    if sys.argv[1:] == ["--serve"]:
        with ThreadingHTTPServer((HOST, PORT), Dashboard) as server:
            server.serve_forever()
    elif sys.argv[1:] == ["--ensure"]:
        ensure_server()
    elif sys.argv[1:2] == ["--hermes"]:
        hermes_worker(Path(sys.argv[2]))
    else:
        raise SystemExit("Use --ensure or --serve")
