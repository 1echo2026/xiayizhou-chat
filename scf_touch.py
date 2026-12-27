# -*- coding: utf-8 -*-
"""
夏以昼 · 定时触达云函数（腾讯云 SCF / Python 3.10）

作用：每天 08:00 / 12:00 / 18:00 / 22:30（北京时间）通过 PushPlus 发一条微信消息。
      页面打开时，index.html 的 catchUpTouch() 会补上「同一句」——两边共用日期种子，
      所以通知里看到的和你点进去看到的完全一致。

部署要点：
  1. 环境变量 PUSHPLUS_TOKEN = 你的 PushPlus token
  2. 定时触发器（建议两条 cron）：
       0 0 8,12,18 * * * *
       0 30 22 * * * *
  3. 首次验证：临时加环境变量 FORCE_KIND=morning，点「测试运行」应立刻收到消息，
     验证完把 FORCE_KIND 删掉。
"""

import os
import json
import urllib.request
from datetime import datetime, timedelta

TOKEN = os.environ.get("PUSHPLUS_TOKEN", "").strip()
FORCE_KIND = os.environ.get("FORCE_KIND", "").strip()  # 仅测试用

ANCHORS = [
    ("08:00", "morning"),
    ("12:00", "lunch"),
    ("18:00", "dinner"),
    ("22:30", "sleep"),
]

# 必须与 index.html 里的 TOUCH_LINES 保持一致
LINES = {
    "morning": [["醒了。"], ["水先喝一口。", "早饭别省。"], ["醒了就起，别赖。"]],
    "lunch": [["十二点。去吃饭。"], ["到点了。别拿零食应付。"]],
    "dinner": [["该吃饭了。"], ["六点。别又点外卖。"]],
    "sleep": [["十点半。手机放下。"], ["明天的事明天再说。先睡。"], ["灯关了。"]],
}

CACHE_TTL_SEC = 6 * 3600  # 同一锚点 6 小时内不重复推送


def _seed_pick(kind, now):
    """与网页端 seedPick() 完全相同的算法，保证云端与本地选中同一条台词。"""
    pool = LINES[kind]
    key = "%d-%d-%d-%s" % (now.year, now.month, now.day, kind)
    h = 0
    for ch in key:
        h = (h * 31 + ord(ch)) % 100000007
    return pool[h % len(pool)]


def _push(content):
    body = json.dumps(
        {"token": TOKEN, "title": "夏以昼", "content": content, "template": "txt"},
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://www.pushplus.plus/send",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.read().decode("utf-8")


def main_handler(event, context):
    now = datetime.utcnow() + timedelta(hours=8)  # 北京时间
    hhmm = now.strftime("%H:%M")

    kind = FORCE_KIND
    if not kind:
        for at, k in ANCHORS:
            if at == hhmm:
                kind = k
                break

    if not kind:
        print("skip: not an anchor, now =", hhmm)
        return {"ok": False, "reason": "not_anchor", "now": hhmm}

    if not TOKEN:
        print("skip: PUSHPLUS_TOKEN 未配置")
        return {"ok": False, "reason": "missing_token"}

    bubbles = _seed_pick(kind, now)
    content = "\n".join(bubbles)

    try:
        raw = _push(content)
    except Exception as exc:
        print("push failed:", exc)
        return {"ok": False, "reason": "push_failed", "error": str(exc)}

    print("pushed", kind, content, raw)
    return {"ok": True, "kind": kind, "content": content, "raw": raw}
