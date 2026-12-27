# -*- coding: utf-8 -*-
"""
腾讯云函数 SCF · HTTP 版代理（免费额度方案）

用途：给 GitHub Pages 上的聊天页做模型转发，绕开浏览器跨域。
与 proxy.py 的区别：SCF 不支持 SSE 流式返回，所以这里先等模型写完，
再一次性包成 SSE 格式返回；前端仍会逐字显示，只是首字慢 2-5 秒。

部署：
  1. 新建函数 → Python 3.10 → 粘贴本文件 → 入口 main_handler
  2. 环境变量：API_KEY=你的 DeepSeek Key，UPSTREAM_BASE=https://api.deepseek.com/v1
  3. 超时时间改成 60 秒
  4. 触发管理 → 创建 API 网关触发器 → 路径选 /v1/chat/completions（任意方法）
  5. 把 API 网关的外网地址 + /v1 填到页面设置里的 Base URL
"""

import base64
import json
import os
import urllib.error
import urllib.request

UPSTREAM = os.environ.get("UPSTREAM_BASE", "https://api.deepseek.com/v1").rstrip("/")
API_KEY = os.environ.get("API_KEY", "").strip()

CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type, Authorization",
    "Access-Control-Allow-Methods": "POST, OPTIONS",
}


def _sse(text):
    """把整段文本包成 SSE，让前端的流式解析器照常工作。"""
    out = []
    for ch in text:
        pack = {"choices": [{"delta": {"content": ch}}]}
        out.append("data: " + json.dumps(pack, ensure_ascii=False) + "\n\n")
    out.append("data: [DONE]\n\n")
    return "".join(out)


def _json(code, obj):
    return {
        "statusCode": code,
        "headers": dict(CORS, **{"Content-Type": "application/json; charset=utf-8"}),
        "body": json.dumps(obj, ensure_ascii=False),
        "isBase64Encoded": False,
    }


def main_handler(event, context):
    method = (event.get("httpMethod") or "POST").upper()
    if method == "OPTIONS":
        return {"statusCode": 204, "headers": CORS, "body": "", "isBase64Encoded": False}

    if not API_KEY:
        return _json(500, {"error": {"message": "还没配置环境变量 API_KEY"}})

    # 访问密码：前端把「API Key」填成这个密码，真实密钥只留在环境变量里
    expect = os.environ.get("ACCESS_TOKEN", "").strip()
    if expect:
        hdrs = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
        got = (hdrs.get("authorization") or "").replace("Bearer", "").strip()
        if got != expect:
            return _json(401, {"error": {"message": "unauthorized：页面里的 API Key 要填访问密码"}})

    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        try:
            raw = base64.b64decode(raw).decode("utf-8")
        except Exception:
            pass

    try:
        payload = json.loads(raw or "{}")
    except Exception:
        return _json(400, {"error": {"message": "请求体不是合法 JSON"}})

    # 上游一律要完整结果，再由我们包装成流式
    payload["stream"] = False

    req = urllib.request.Request(
        UPSTREAM + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
    )
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", "Bearer " + API_KEY)

    try:
        with urllib.request.urlopen(req, timeout=55) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "ignore")
        except Exception:
            pass
        return _json(e.code, {"error": {"message": body[:400] or str(e)}})
    except Exception as e:
        return _json(502, {"error": {"message": str(e)}})

    try:
        text = data["choices"][0]["message"]["content"]
    except Exception:
        return _json(502, {"error": {"message": "上游返回格式异常"}})

    return {
        "statusCode": 200,
        "headers": dict(CORS, **{
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache",
        }),
        "body": _sse(text),
        "isBase64Encoded": False,
    }
