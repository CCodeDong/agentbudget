#!/usr/bin/env python3
"""
experiments/retrieval/selectors.py —— 检索器（选择器）对比：词法 / BM25 / 嵌入。

用途
  论文 §6.7 的"得分分布"信号依赖一个**检索器**。当前主实验用的是词法打分器
  （`projects/agentbudget4cj/src/tool.cj` 的 `scorePrepared`）。本文件提供一个
  参考实现，供"换检索器后信号是否仍然成立"的泛化实验（E3）使用。

三种选择器
  lexical   : 逐字复刻 Cangjie 侧的打分规则（+10 工具名包含、+3 desc 命中、
              +3 keyword 命中、+1 param 命中；停用词、去重）
  bm25      : 经典 BM25（k1=1.5, b=0.75），对工具描述的 token 化
  embedding : 接口占位——需要外部嵌入模型（本地模型或 API），本文件不依赖任何
              第三方库。传入可调用对象即可。

**注意**：lexical 是"参考实现"，不是被实验使用的那一份——Cangjie 侧才是权威。
本文件只用于泛化实验的对照，不改变任何已报告的结论。

用法（CLI）
  python experiments/retrieval/selectors.py --taskbank tasks/taskbank_v1.json --sel lexical
  python experiments/retrieval/selectors.py --taskbank tasks/taskbank_v1.json \
      --sel lexical,bm25 --topk 1,3,5
"""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter
from pathlib import Path

# ---- 停用词：与 tool.cj 的 isStopword 保持一致 ----
STOPWORDS = {
    "the", "a", "an", "and", "for", "from", "with", "about", "that", "this",
    "my", "me", "to", "of", "in", "on", "at", "is", "it", "up", "get", "look",
    "please", "next", "last",
}

# ---- 工具清单（与 experiments/experiment.py 的 TOOLS 一致：名称/描述/参数） ----
TOOLS = [
    {"name": "calendar.create", "desc": "create a calendar event", "params": ["title", "start"]},
    {"name": "contact.lookup", "desc": "look up a contact by name", "params": ["name"]},
    {"name": "file.search", "desc": "search files by keyword", "params": ["query", "limit"]},
    {"name": "notice.send", "desc": "send a notification", "params": ["text"]},
    {"name": "web.search", "desc": "search the web", "params": ["query", "limit"]},
    {"name": "sms.send", "desc": "send a text message", "params": ["to", "body"]},
    {"name": "email.compose", "desc": "compose an email", "params": ["to", "subject", "body"]},
    {"name": "music.play", "desc": "play music by name", "params": ["track"]},
    {"name": "map.navigate", "desc": "navigate to a destination", "params": ["place"]},
    {"name": "timer.set", "desc": "set a countdown timer", "params": ["minutes"]},
    {"name": "alarm.create", "desc": "create an alarm", "params": ["time"]},
    {"name": "weather.query", "desc": "query the weather forecast", "params": ["city"]},
    {"name": "translate.text", "desc": "translate text", "params": ["text", "target"]},
    {"name": "clipboard.read", "desc": "read the clipboard", "params": []},
    {"name": "battery.status", "desc": "report battery status", "params": []},
]


def normalize_words(q_lower: str):
    """与 tool.cj normalizeQueryWords 一致：len>=2、非停用词、去重。"""
    seen, out = set(), []
    for w in q_lower.split():
        if len(w) >= 2 and w not in STOPWORDS and w not in seen:
            seen.add(w)
            out.append(w)
    return out


def lexical_scores(query: str, tools=TOOLS):
    """逐条复刻 tool.cj scorePrepared 的规则。"""
    q = query.lower()
    words = normalize_words(q)
    out = []
    for t in tools:
        name = t["name"].lower()
        desc = t["desc"].lower()
        params = " ".join(t["params"]).lower()
        s = 0
        if name in q:
            s += 10
        for w in words:
            if w in desc:
                s += 3
            if w in params:
                s += 1
        out.append(s)
    return out


def _tokens(s: str):
    return [w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOPWORDS]


def bm25_scores(query: str, tools=TOOLS, k1=1.5, b=0.75):
    docs = [_tokens(t["name"] + " " + t["desc"] + " " + " ".join(t["params"])) for t in tools]
    n = len(docs)
    avgdl = sum(len(d) for d in docs) / max(1, n)
    df = Counter()
    for d in docs:
        for w in set(d):
            df[w] += 1
    qts = _tokens(query)
    scores = []
    for d in docs:
        tf = Counter(d)
        s = 0.0
        for q in qts:
            if q not in tf:
                continue
            idf = math.log(1 + (n - df.get(q, 0) + 0.5) / (df.get(q, 0) + 0.5))
            s += idf * (tf[q] * (k1 + 1)) / (tf[q] + k1 * (1 - b + b * len(d) / max(1e-9, avgdl)))
        scores.append(s)
    return scores


def embedding_scores(query: str, embed_fn):
    """调用外部 embed_fn(text) -> vector 的占位实现。

    需要外部模型（本地/API）。没有模型时调用会抛 RuntimeError。
    """
    if embed_fn is None:
        raise RuntimeError(
            "embedding 选择器需要一个嵌入模型（embed_fn）；本包内没有提供。"
        )
    qv = embed_fn(query)
    out = []
    for t in TOOLS:
        dv = embed_fn(t["name"] + " " + t["desc"])
        num = sum(a * b for a, b in zip(qv, dv))
        den = math.sqrt(sum(a * a for a in qv)) * math.sqrt(sum(b * b for b in dv))
        out.append(num / den if den else 0.0)
    return out


SCORERS = {"lexical": lexical_scores, "bm25": bm25_scores}


def topk(scores, k):
    idx = sorted(range(len(scores)), key=lambda i: (-scores[i], i))[:k]
    return [TOOLS[i]["name"] for i in idx]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--taskbank", default=str(Path(__file__).resolve().parents[2] / "tasks" / "taskbank_v1.json"))
    ap.add_argument("--sel", default="lexical,bm25")
    ap.add_argument("--topk", default="1,3,5")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    bank = json.loads(Path(args.taskbank).read_text(encoding="utf-8"))
    tasks = bank["tasks"]
    if args.limit:
        tasks = tasks[: args.limit]
    ks = [int(x) for x in args.topk.split(",")]
    sels = [s.strip() for s in args.sel.split(",")]

    for sel in sels:
        fn = SCORERS.get(sel)
        if fn is None:
            print(f"  ⚠️ 跳过未知选择器: {sel}")
            continue
        for k in ks:
            hit = 0
            for t in tasks:
                s = fn(t["utterance"])
                names = topk(s, k)
                if t["gold_tool"] in names:
                    hit += 1
            print(f"  {sel:<8} k={k}  gold-in-topk: {hit}/{len(tasks)} = {hit/len(tasks):.3f}")


if __name__ == "__main__":
    main()
