#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
夏以昼聊天页 · 本地代理服务器

作用有两个：
  1. 提供静态文件（index.html / assets）
  2. 把 /proxy/chat 转发到你的大模型接口，避开浏览器 CORS，key 也不用写进页面

用法：
  # 真模型（推荐）
  set API_KEY=sk-xxxx
  python proxy.py --base https://api.deepseek.com/v1 --model deepseek-chat

  # 没有 key 也能先试跑流式效果
  python proxy.py --mock

  # 自定义端口
  python proxy.py --port 8124
"""

import argparse
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(ROOT, "config.json")

CFG = {
    "base": os.environ.get("UPSTREAM_BASE", "https://api.openai.com/v1").rstrip("/"),
    "key": os.environ.get("API_KEY", "").strip(),
    "mock": False,
}
FORCE_MOCK = False

MOCK_REPLY = "（现在是模拟模式，还没接上模型）\n在设置里填一次 API Key，我就会真的回答你。"


def read_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def write_config(data):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def lan_ips():
    """列出本机在局域网里的 IPv4 地址，方便手机访问。"""
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.4)
        s.connect(("223.5.5.5", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            ips.append(ip)
    except Exception:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def log_message(self, fmt, *args):
        # 只报错，不刷屏
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")

    def end_headers(self):
        # 静态资源也带上，避免偶发跨域问题
        if self.path.startswith("/proxy/"):
            pass
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/health":
            body = b'{"ok":true}'
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/config":
            cfg = read_config()
            body = json.dumps({
                "base": cfg.get("base", ""),
                "model": cfg.get("model", ""),
                "key": cfg.get("key", ""),
                "engine": cfg.get("engine", ""),
                "hasKey": bool(cfg.get("key") or CFG["key"]),
            }, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path.endswith("config.json"):
            self.send_error(403, "forbidden")
            return
        return super().do_GET()

    def do_POST(self):
        if self.path.startswith("/api/config"):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                payload = {}
            cfg = read_config()
            for k in ("base", "model", "key", "engine"):
                if k in payload:
                    if k == "base" and payload[k] in ("", "proxy"):
                        continue
                    cfg[k] = payload[k]
            ok = write_config(cfg)
            if cfg.get("base"):
                CFG["base"] = str(cfg["base"]).rstrip("/")
            if cfg.get("key"):
                CFG["key"] = str(cfg["key"]).strip()
            if not FORCE_MOCK:
                CFG["mock"] = not bool(CFG["key"])
            body = json.dumps({"ok": ok}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if not (self.path.startswith("/proxy/chat")
                or self.path.startswith("/v1/chat/completions")
                or self.path.startswith("/chat/completions")):
            self.send_error(404, "not found")
            return

        # 部署到公网时用 ACCESS_TOKEN 设访问密码
        expect = os.environ.get("ACCESS_TOKEN", "").strip()
        if expect:
            got = (self.headers.get("Authorization") or "").replace("Bearer", "").strip()
            if got != expect:
                body = json.dumps({"error": {"message": "unauthorized"}}).encode("utf-8")
                self.send_response(401)
                self._cors()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            payload = {}

        if CFG["mock"] or not CFG["key"]:
            self._mock(payload)
        else:
            self._forward(payload)

    # ---------- 真模型转发 ----------
    def _forward(self, payload):
        url = CFG["base"] + "/chat/completions"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", "Bearer " + CFG["key"])

        try:
            resp = urllib.request.urlopen(req, timeout=180)
        except urllib.error.HTTPError as e:
            body = b""
            try:
                body = e.read()
            except Exception:
                pass
            self.send_response(e.code)
            self._cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        except Exception as e:
            body = json.dumps({"error": {"message": str(e)}}).encode("utf-8")
            self.send_response(502)
            self._cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        ctype = resp.headers.get("Content-Type", "application/json")
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        try:
            while True:
                chunk = resp.read(512)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            try:
                resp.close()
            except Exception:
                pass

    # ---------- 无 key 时的流式模拟 ----------
    def _mock(self, payload):
        stream = bool(payload.get("stream", True))
        self.send_response(200)
        self._cors()
        self.send_header("Cache-Control", "no-cache")

        if not stream:
            body = json.dumps(
                {"choices": [{"message": {"role": "assistant", "content": MOCK_REPLY.replace("\n", " ")}}]},
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.end_headers()
        try:
            for ch in MOCK_REPLY:
                pack = {"choices": [{"delta": {"content": ch}}]}
                line = "data: " + json.dumps(pack, ensure_ascii=False) + "\n\n"
                self.wfile.write(line.encode("utf-8"))
                self.wfile.flush()
                time.sleep(0.028)
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8124")))
    ap.add_argument("--host", default="0.0.0.0", help="监听地址，0.0.0.0 表示局域网内的手机也能访问")
    ap.add_argument("--base", default=None, help="上游接口，例如 https://api.deepseek.com/v1")
    ap.add_argument("--key", default=None, help="API Key，也可用环境变量 API_KEY")
    ap.add_argument("--model", default=None, help="仅用于提示，真正模型由页面设置决定")
    ap.add_argument("--mock", action="store_true", help="不调真模型，只返回流式假数据")
    global FORCE_MOCK
    args = ap.parse_args()
    FORCE_MOCK = bool(args.mock)

    saved = read_config()
    if saved.get("base"):
        CFG["base"] = str(saved["base"]).rstrip("/")
    if saved.get("key"):
        CFG["key"] = str(saved["key"]).strip()

    if args.base:
        CFG["base"] = args.base.rstrip("/")
    if args.key:
        CFG["key"] = args.key.strip()

    # 命令行传了凭据就写进 config.json，下次不用再传
    if args.base or args.key:
        merged = dict(saved)
        merged["base"] = CFG["base"]
        merged["key"] = CFG["key"]
        write_config(merged)

    CFG["mock"] = FORCE_MOCK or not CFG["key"]

    mode = "MOCK（模拟流式）" if CFG["mock"] else "转发到 " + CFG["base"]
    print("=" * 54)
    print(" 夏以昼聊天页")
    print(" 本机： http://127.0.0.1:%d/index.html" % args.port)
    if args.host == "0.0.0.0":
        for ip in lan_ips():
            print(" 手机： http://%s:%d/index.html   （连同一个 Wi-Fi）" % (ip, args.port))
    print(" 代理： /proxy/chat  ->  " + mode)
    print(" 配置： " + CONFIG_PATH)
    if CFG["mock"]:
        print(" 提示： 还没配 key，当前是模拟流式。设置里填一次就会存进 config.json")
    if args.host == "0.0.0.0":
        print(" 提醒： 同一网络下的人也能打开这个地址，用完关掉即可")
    print("=" * 54)

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
