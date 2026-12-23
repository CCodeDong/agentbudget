#!/usr/bin/env python3
"""Tool/query embeddings for the semantic-retrieval experiment (docs/22).

The Cangjie engine stays dependency-free: it only ever sees an integer vector
index-aligned with the pool. This script produces those vectors from a local
Ollama embedding model and caches the tool side once.

    python experiments/embed_tools.py            # build/refresh the cache
    python experiments/embed_tools.py --check    # verify a few queries
"""

import argparse
import json
import math
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / "tool_embeddings.json"
OLLAMA = "http://127.0.0.1:11434"
MODEL = "bge-m3"

sys.path.insert(0, str(HERE))
import experiment as ex  # noqa: E402

# Chinese keywords mirror src/main.cj (scoring-only there, embedding-only here).
KEYWORDS = {
    "calendar.create": "日历 日程 会议 安排 提醒",
    "contact.lookup": "联系人 通讯录 查人 电话",
    "file.search": "文件 搜索 查找 文档 资料",
    "notice.send": "通知 提醒 消息",
    "web.search": "网页 搜索 网络 网上 查",
    "sms.send": "短信 发送 消息 手机",
    "email.compose": "邮件 邮箱 写信 发送",
    "music.play": "音乐 播放 歌曲",
    "map.navigate": "导航 地图 路线",
    "timer.set": "计时器 倒计时 定时 分钟",
    "alarm.create": "闹钟 提醒 定时",
    "weather.query": "天气 气温 预报",
    "translate.text": "翻译 中文 英文",
    "clipboard.read": "剪贴板 复制 粘贴",
    "battery.status": "电池 电量 续航",
}


def tool_text(t):
    return (f"{t['name']}: {t['desc']}. parameters: {' '.join(t['params'])}. "
            f"{KEYWORDS.get(t['name'], '')}").strip()


def embed(text):
    """One embedding from Ollama, tolerant of both API shapes."""
    payload = json.dumps({"model": MODEL, "prompt": text, "input": text}).encode()
    req = urllib.request.Request(OLLAMA + "/api/embeddings", data=payload,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        d = json.loads(r.read().decode())
    if "embedding" in d:
        return d["embedding"]
    if "embeddings" in d:
        return d["embeddings"][0]
    raise RuntimeError(f"unexpected embedding response: {str(d)[:200]}")


def cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def build():
    texts = [tool_text(t) for t in ex.TOOLS]
    vecs = [embed(t) for t in texts]
    data = {"model": MODEL, "tools": [t["name"] for t in ex.TOOLS],
            "texts": texts, "vectors": vecs}
    CACHE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {CACHE} ({len(vecs)} vectors, dim {len(vecs[0])})")


def load():
    return json.loads(CACHE.read_text(encoding="utf-8"))


def semantic_vector(query, data=None):
    """0..100 integer scores, index-aligned with TOOLS, for one query."""
    data = data or load()
    qv = embed(query)
    out = []
    for v in data["vectors"]:
        c = cosine(qv, v)
        s = int(round(c * 100))
        out.append(max(0, min(100, s)))
    return out


def check(samples):
    data = load()
    for q in samples:
        vec = semantic_vector(q, data)
        order = sorted(zip(data["tools"], vec), key=lambda p: -p[1])[:3]
        print(f"{q}\n   -> {order}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(sys.argv[1:])
    if args.check:
        check([
            "search my files for the quarterly report",
            "搜索 文件 季度 报告",
            "send a message to my friend",
            "what is the weather like tomorrow",
        ])
        return
    build()


if __name__ == "__main__":
    main()
