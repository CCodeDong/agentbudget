#!/usr/bin/env python3
"""
Experiment harness for the on-device multi-agent context-budget scheduler.

WHAT THIS MEASURES
    For each task, under a given network profile, the harness asks the Cangjie
    decision engine (``projects/agentbudget4cj``) where a step should execute and
    how the tool context should be rendered, assembles the prompt accordingly,
    calls the model, and verifies the resulting tool call.

    It then reports, per (mode, network profile):
      * task success rate
      * prompt tokens consumed
      * measured end-to-end latency
      * cloud calls consumed and route distribution

WHAT THIS DOES **NOT** MEASURE
    The default endpoint is the mock simulator (``mock_llm_server.py``), because
    the pipeline must be provably correct before a real model is wired in.
    Numbers produced against the mock are *pipeline validation*:
      * success rate and prompt tokens are meaningful as a demonstration that the
        harness exercises the intended tradeoff;
      * latency is SIMULATED by the mock and must never be reported as a result.
    For paper numbers, point ``--edge-url`` / ``--cloud-url`` at a real endpoint
    (Ollama or llama.cpp on the edge node, a cloud API for the cloud tier).

DESIGN CONSTRAINT
    Subprocess pipes are unavailable in this sandbox, so the engine is driven
    through FILE REDIRECTION. See docs/05-实验管线接口.md.

USAGE
    python experiment.py --out results
    python experiment.py --out results --edge-url http://127.0.0.1:11434/v1 --cloud-url https://api.example/v1
"""

import argparse
import csv
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parent
DEFAULT_ENGINE = WORKSPACE / "projects" / "agentbudget4cj" / "bin" / "agentbudget4cj.exe"


# ---------------------------------------------------------------------------
# Tool pool -- MUST mirror `defaultPool()` in projects/agentbudget4cj/src/main.cj
# ---------------------------------------------------------------------------

def _schema(name, desc, params):
    props = {p: {"type": "string", "description": f"the {p} argument"} for p in params}
    return {
        "name": name,
        "description": (
            f"{desc} -- a verbose description mirroring what an MCP server really ships, "
            "including usage notes that inflate the injected context"
        ),
        "inputSchema": {"type": "object", "properties": props, "required": list(params)},
    }


TOOLS = [
    {"name": "calendar.create", "desc": "create a calendar event", "params": ["title", "start"],
     "schema": _schema("calendar.create", "create a calendar event", ["title", "start"])},
    {"name": "contact.lookup", "desc": "look up a contact by name", "params": ["name"],
     "schema": _schema("contact.lookup", "look up a contact by name", ["name"])},
    {"name": "file.search", "desc": "search files by keyword", "params": ["query", "limit"],
     "schema": _schema("file.search", "search files by keyword", ["query", "limit"])},
    {"name": "notice.send", "desc": "send a notification", "params": ["text"],
     "schema": _schema("notice.send", "send a notification", ["text"])},
    {"name": "web.search", "desc": "search the web", "params": ["query", "limit"],
     "schema": _schema("web.search", "search the web", ["query", "limit"])},
    # Distractors -- must mirror defaultPool() in src/main.cj. A five-tool pool
    # makes top-k retrieval trivially correct and hides the cost side of
    # compression, so the pool is deliberately enlarged here.
    {"name": "sms.send", "desc": "send a text message", "params": ["to", "body"],
     "schema": _schema("sms.send", "send a text message", ["to", "body"])},
    {"name": "email.compose", "desc": "compose an email", "params": ["to", "subject", "body"],
     "schema": _schema("email.compose", "compose an email", ["to", "subject", "body"])},
    {"name": "music.play", "desc": "play music by name", "params": ["track"],
     "schema": _schema("music.play", "play music by name", ["track"])},
    {"name": "map.navigate", "desc": "navigate to a destination", "params": ["place"],
     "schema": _schema("map.navigate", "navigate to a destination", ["place"])},
    {"name": "timer.set", "desc": "set a countdown timer", "params": ["minutes"],
     "schema": _schema("timer.set", "set a countdown timer", ["minutes"])},
    {"name": "alarm.create", "desc": "create an alarm", "params": ["time"],
     "schema": _schema("alarm.create", "create an alarm", ["time"])},
    {"name": "weather.query", "desc": "query the weather forecast", "params": ["city"],
     "schema": _schema("weather.query", "query the weather forecast", ["city"])},
    {"name": "translate.text", "desc": "translate text", "params": ["text", "target"],
     "schema": _schema("translate.text", "translate text", ["text", "target"])},
    {"name": "clipboard.read", "desc": "read the clipboard", "params": [],
     "schema": _schema("clipboard.read", "read the clipboard", [])},
    {"name": "battery.status", "desc": "report battery status", "params": [],
     "schema": _schema("battery.status", "report battery status", [])},
]


# ---------------------------------------------------------------------------
# Task set
#
# Deliberately small but varied, and every utterance carries the lexical signal
# that the naive selector keys on. That is the point: with a lexical selector,
# retrieval failures are a property of the task wording, which is exactly the
# phenomenon the budget scheduler has to survive.
# ---------------------------------------------------------------------------

def _tasks():
    out = []
    specs = [
        ("calendar.create", ["title", "start"], "hard", [
            "create a calendar event for the design review tomorrow at three",
            "add a calendar event titled standup every weekday morning",
            "put a calendar event on my schedule for the client call",
            "schedule a calendar event for the project kickoff on friday",
            "make a calendar event for the dentist appointment next tuesday",
            "create a calendar event to remind me about the conference talk",
        ]),
        ("contact.lookup", ["name"], "easy", [
            "look up a contact named Li Wei in my address book",
            "find the contact record for my supervisor Zhang",
            "find the contact card for the person from the vendor",
            "search my contact list for the person from the vendor",
            "look up a contact so I can email the teaching assistant",
            "identify the contact name from yesterday's meeting invite",
        ]),
        ("file.search", ["query", "limit"], "medium", [
            "search files for the quarterly report draft",
            "find files containing the budget spreadsheet",
            "search my files for the lecture slides from last week",
            "locate files by keyword about the literature review",
            "search files for anything mentioning the experiment log",
            "find the file with the project proposal revision",
        ]),
        ("notice.send", ["text"], "easy", [
            "send a notification to remind me about the deadline",
            "post a notification that the build finished",
            "send a notification with the meeting link",
            "push a notification about the low battery warning",
            "send a notification telling me to submit the assignment",
            "post a notification when the download completes",
        ]),
        ("web.search", ["query", "limit"], "medium", [
            "search the web for the latest news on agent frameworks",
            "search online for tomorrow's weather forecast",
            "search the web for the documentation of that API",
            "find online the release notes for the new version",
            "search the web for recent papers about on-device inference",
            "search online for the train schedule to the conference",
        ]),
    ]
    for gold, req, diff, utterances in specs:
        for i, u in enumerate(utterances):
            out.append({
                "id": f"{gold}#{i}",
                "utterance": u,
                "gold_tool": gold,
                "required_args": req,
                "difficulty": {"easy": 0.2, "medium": 0.5, "hard": 0.8}[diff],
            })
    return out


TASKS = _tasks()


def _tasks_zh():
    """The same five gold tools and arguments, phrased in Chinese.

    Words are space-separated because the engine's lexical matcher splits on
    spaces (see docs/20). The gold tool, required arguments and difficulty are
    identical to the English set, so the two runs are comparable per task.
    """
    out = []
    specs = [
        ("calendar.create", ["title", "start"], "hard", [
            "在 日历 上 安排 一个 会议 标题 设计 评审 开始 明天 三点",
            "创建 一个 日程 标题 站会 开始 每个 工作日 早上",
            "把 会议 加到 日历 标题 客户 电话 开始 十点",
            "安排 日程 标题 项目 启动 开始 周五",
            "日历 里 新建 会议 标题 看牙 开始 下周二",
            "帮我 创建 一个 日程 会议 标题 学术 报告 开始 下午",
        ]),
        ("contact.lookup", ["name"], "easy", [
            "在 通讯录 里 查 联系人 名字 李伟",
            "找 联系人 名字 张老师",
            "查 联系人 电话 供应商 的 那位",
            "在 通讯录 搜索 联系人 名字 助教",
            "查 一下 联系人 名字 王芳",
            "从 昨天的 会议 邀请 里 找 联系人 名字",
        ]),
        ("file.search", ["query", "limit"], "medium", [
            "搜索 文件 关键字 季度 报告 草稿 数量 十",
            "查找 文档 预算 表格 数量 五",
            "搜索 文件 里 上周 的 课件 数量 十",
            "查找 资料 文献 综述 数量 三",
            "搜索 文件 实验 日志 数量 十",
            "查找 文件 项目 方案 修订 数量 五",
        ]),
        ("notice.send", ["text"], "easy", [
            "发 一个 通知 内容 截止 日期 快到了",
            "发 通知 内容 编译 完成",
            "发 一个 提醒 通知 内容 会议 链接",
            "发 通知 内容 电量 低",
            "发 提醒 通知 内容 记得 交 作业",
            "发 一个 通知 内容 下载 完成",
        ]),
        ("web.search", ["query", "limit"], "medium", [
            "网页 搜索 最新 智能体 框架 新闻 数量 十",
            "网上 搜索 明天 天气 预报 数量 五",
            "网页 搜索 那个 接口 文档 数量 三",
            "网上 查找 新 版本 发布 说明 数量 五",
            "网页 搜索 端侧 推理 论文 数量 十",
            "网上 搜索 去 会议 的 火车 时刻 数量 五",
        ]),
    ]
    for gold, req, diff, utterances in specs:
        for i, u in enumerate(utterances):
            out.append({
                "id": f"{gold}#zh{i}",
                "utterance": u,
                "gold_tool": gold,
                "required_args": req,
                "difficulty": {"easy": 0.2, "medium": 0.5, "hard": 0.8}[diff],
            })
    return out


TASKS_ZH = _tasks_zh()


def _tasks_hard():
    """Deliberately difficult queries for the docs/21 evaluation.

    Three shapes, each with a controlled failure mode:
      no_signal  nothing matches lexically; the gold tool sits at pool position
                 6-8, so the historical k=5 fallback cannot reach it.
      weak_gold  a distractor matches two description words (+6) while the gold
                 tool matches only its parameter names (+1 each); the alpha rule
                 puts the gold below the threshold.
      ambiguous  two tools tie at the top; the gold is one of them, so any
                 threshold that includes either should include the gold.
    """
    out = []
    def add(gold, req, diff, ids, utterances, kind):
        for u in utterances:
            out.append({
                "id": f"{gold}#{kind}{len([x for x in out if x['gold_tool'] == gold and x['kind'] == kind])}",
                "utterance": u,
                "gold_tool": gold,
                "required_args": req,
                "difficulty": {"easy": 0.2, "medium": 0.5, "hard": 0.8}[diff],
                "kind": kind,
            })

    # no_signal: gold lives at positions 6-8 (sms, email, music) -- beyond the
    # first five tools that the k=5 fallback injects.
    for gold, req in (("sms.send", ["to", "body"]),
                      ("email.compose", ["to", "subject", "body"]),
                      ("music.play", ["track"])):
        add(gold, req, "easy", None, [
            "please help me with this thing",
            "do the usual thing for me",
            "just take care of it",
            "work on that for a moment",
        ], "nosig")

    # weak_gold: two distractor description words dominate, gold only matches a
    # parameter name.
    add("calendar.create", ["title", "start"], "hard", None, [
        "send a message about the title",
        "send a text message with the start value",
    ], "weak")
    add("contact.lookup", ["name"], "hard", None, [
        "send a message and compose an email with the name",
        "send a text message with the name of the contact",
    ], "weak")
    add("file.search", ["query", "limit"], "hard", None, [
        "send a message with the query and the limit",
        "compose an email with the query and limit",
    ], "weak")
    add("notice.send", ["text"], "hard", None, [
        "compose an email with the text",
        "send a text message with the text",
    ], "weak")
    add("web.search", ["query", "limit"], "hard", None, [
        "send a message with the query and the limit value",
        "compose an email about the query and limit",
    ], "weak")

    # ambiguous: two tools tie at the top; the gold is one of the tied pair.
    add("file.search", ["query", "limit"], "medium", None, [
        "search files and search the web",
        "search the web for files",
    ], "ambig")
    add("web.search", ["query", "limit"], "medium", None, [
        "search the web and search my files",
        "search files then search the web",
    ], "ambig")
    add("notice.send", ["text"], "easy", None, [
        "send a notification and send a text message",
        "send a text message or a notification",
    ], "ambig")
    add("sms.send", ["to", "body"], "easy", None, [
        "send a text message and send a notification",
        "send a notification or a text message",
    ], "ambig")
    add("music.play", ["track"], "easy", None, [
        "play music by name and look up a contact by name",
        "play music and look up a contact",
    ], "ambig")

    return out


TASKS_HARD = _tasks_hard()


def _tasks_para():
    """Clear intent, no lexical overlap: the case semantics should win.

    Each utterance is something a person would say with an obvious intent,
    while sharing almost no words with the English tool description.
    """
    specs = [
        ("calendar.create", ["title", "start"], "hard", [
            "what is on my agenda tomorrow at three",
            "block out an hour for the design review on friday",
        ]),
        ("contact.lookup", ["name"], "easy", [
            "how do I reach my supervisor Zhang",
            "get me the number for the vendor guy",
        ]),
        ("file.search", ["query", "limit"], "medium", [
            "dig up the slides I used last week",
            "where did I save the budget spreadsheet",
        ]),
        ("notice.send", ["text"], "easy", [
            "remind me to submit the homework before midnight",
            "ping me when the build finishes",
        ]),
        ("web.search", ["query", "limit"], "medium", [
            "look up the release notes for this version",
            "who won the match last night",
        ]),
        ("music.play", ["track"], "easy", [
            "put on something by Taylor Swift",
        ]),
        ("weather.query", ["city"], "easy", [
            "do I need an umbrella tomorrow",
        ]),
    ]
    out = []
    for gold, req, diff, utterances in specs:
        for i, u in enumerate(utterances):
            out.append({"id": f"{gold}#para{i}", "utterance": u, "gold_tool": gold,
                        "required_args": req,
                        "difficulty": {"easy": 0.2, "medium": 0.5, "hard": 0.8}[diff]})
    return out


TASKS_PARA = _tasks_para()


# ---------------------------------------------------------------------------
# Network profiles
# ---------------------------------------------------------------------------

NET_PROFILES = {
    # name: (tier, rtt_ms, metered, lan)
    "wifi":        ("wifi", 20, False, True),
    "wifi_nolan":  ("wifi", 20, False, False),
    "weak_lan":    ("weak", 1500, True, True),
    "weak_nolan":  ("weak", 1500, True, False),
    "offline":     ("offline", 0, False, False),
}


# ---------------------------------------------------------------------------
# Bridge to the Cangjie decision engine
# ---------------------------------------------------------------------------

class DecisionEngine:
    def __init__(self, exe: Path, pool_limit: int = 0):
        self.exe = Path(exe)
        self.pool_limit = pool_limit
        if not self.exe.exists():
            raise FileNotFoundError(
                f"decision engine not found: {self.exe}\n"
                f"build it first:  powershell -ExecutionPolicy Bypass -File tools\\cj.ps1 "
                f"-Project agentbudget4cj bin"
            )

    def plan_batch(self, requests, pre_verbs=None):
        """Drive the CLI over file redirection (pipes are unavailable).

        The scratch files live inside the session workspace rather than the
        system temp directory: the sandbox denies writes that a child process
        creates under the OS temp root, but the workspace is always writable.

        Each batch is a FRESH process, so the pool limit has to be re-sent as the
        first line of every batch -- the `pool` verb is stateful but the process
        is not persistent. Its acknowledgement line is filtered back out.

        `pre_verbs` are stateful CLI verbs sent after the pool line and before
        the requests (e.g. `noise|<pct>|<seed>` for the error-propagation
        study). They must come after `pool|n` because that verb rebuilds the
        pool and would discard settings applied before it.
        """
        lines = []
        if self.pool_limit > 0:
            lines.append(f"pool|{self.pool_limit}")
        for v in (pre_verbs or []):
            lines.append(v)
        for r in requests:
            lines.append(
                f'{r["difficulty"]} {r["tier"]} {r["rtt_ms"]} {int(r["metered"])} '
                f'{int(r["lan"])} {r["tokens_spent"]} {r["token_cap"]} '
                f'{r["cloud_calls_left"]} {r["mode"]} {r["top_k"]} {r["query"]}'
            )
        scratch = HERE / "_tmp"
        scratch.mkdir(parents=True, exist_ok=True)
        inp = scratch / "engine_in.txt"
        outp = scratch / "engine_out.txt"
        inp.write_text("\n".join(lines) + "\n", encoding="utf-8")  # no BOM
        if outp.exists():
            outp.unlink()
        cmd = f'cmd /c ""{self.exe}" < "{inp}" > "{outp}" 2>&1"'
        subprocess.run(cmd, shell=True, check=False)
        raw = outp.read_text(encoding="utf-8", errors="replace").splitlines()
        # Every stateful verb acknowledges with an `ok\t...` line. Plan
        # decisions never start with `ok`, so filtering by that prefix drops
        # pool/noise/tnoise acknowledgements without touching results.
        raw = [ln for ln in raw if not ln.startswith("ok\t")]

        out = []
        for line in raw:
            parts = line.split("\t")
            if len(parts) < 7:
                out.append({"error": line})
                continue
            out.append({
                "route": parts[0], "msg_form": parts[1], "tool_strategy": parts[2],
                "tool_tokens": int(parts[3]) if parts[3].isdigit() else -1,
                # k_used == 0 means every tool's full schema was injected.
                "k_used": int(parts[4]) if parts[4].isdigit() else -1,
                "selected": [s for s in parts[5].split(",") if s],
                "reason": parts[6],
            })
        if len(out) != len(requests):
            raise RuntimeError(f"engine returned {len(out)} lines for {len(requests)} requests")
        return out

    def codec_batch(self, pairs):
        """Render inter-agent messages.

        pairs: (form, budget, from, to, intent, payload) where `budget` is the
        character budget of the truncating `summary` form. It is a parameter so
        the effect of truncation strength can be swept; the report's claim that
        the truncating form is dominated must hold across budgets, not at one
        hand-picked value.

        Returns [(rendered, token_cost)]. The rendering stays inside the Cangjie
        artifact on purpose -- if Python rendered these, the experiment would be
        measuring Python's codec rather than the library under study.
        """
        lines = [f"codec|{form}|{budget}|{frm}|{to}|{intent}|{payload}"
                 for form, budget, frm, to, intent, payload in pairs]
        scratch = HERE / "_tmp"
        scratch.mkdir(parents=True, exist_ok=True)
        inp = scratch / "codec_in.txt"
        outp = scratch / "codec_out.txt"
        inp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if outp.exists():
            outp.unlink()
        cmd = f'cmd /c ""{self.exe}" < "{inp}" > "{outp}" 2>&1"'
        subprocess.run(cmd, shell=True, check=False)
        raw = outp.read_text(encoding="utf-8", errors="replace").splitlines()
        out = []
        for line in raw:
            parts = line.split("\t")
            if len(parts) < 2:
                out.append(("", 0))
                continue
            out.append((parts[0], int(parts[1]) if parts[1].isdigit() else 0))
        if len(out) != len(pairs):
            raise RuntimeError(f"codec returned {len(out)} lines for {len(pairs)} messages")
        return out

    def codec2_batch(self, pairs):
        """Render messages under a required-argument contract.

        pairs: (form, budget, from, to, intent, required, payload), where
        `form` may be `auto` and `required` is a list of parameter names that
        must still be readable after truncation.

        Returns [(rendered, token_cost, actual_form)]. The third field is the
        form the artifact actually chose; `auto` never comes back verbatim.
        """
        lines = []
        for form, budget, frm, to, intent, required, payload in pairs:
            reqcsv = ",".join(required) if required else "-"
            lines.append(f"codec2|{form}|{budget}|{frm}|{to}|{intent}|{reqcsv}|{payload}")
        scratch = HERE / "_tmp"
        scratch.mkdir(parents=True, exist_ok=True)
        inp = scratch / "codec2_in.txt"
        outp = scratch / "codec2_out.txt"
        inp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if outp.exists():
            outp.unlink()
        cmd = f'cmd /c ""{self.exe}" < "{inp}" > "{outp}" 2>&1"'
        subprocess.run(cmd, shell=True, check=False)
        raw = outp.read_text(encoding="utf-8", errors="replace").splitlines()
        out = []
        for line in raw:
            parts = line.split("\t")
            if len(parts) < 3:
                raise RuntimeError(f"codec2 bad response: {line[:160]}")
            out.append((parts[0], int(parts[1]) if parts[1].isdigit() else 0, parts[2]))
        if len(out) != len(pairs):
            raise RuntimeError(f"codec2 returned {len(out)} lines for {len(pairs)} messages")
        return out

    def codec3_batch(self, pairs):
        """Budget-aware rendering (docs/21).

        pairs: (form, budget, from, to, intent, required, tokleft, payload).
        `auto` uses the lossless form when it fits and otherwise the largest
        truncation that does, with the required-name header kept.
        """
        lines = []
        for form, budget, frm, to, intent, required, tokleft, payload in pairs:
            reqcsv = ",".join(required) if required else "-"
            lines.append(f"codec3|{form}|{budget}|{frm}|{to}|{intent}|{reqcsv}|"
                         f"{tokleft}|{payload}")
        scratch = HERE / "_tmp"
        scratch.mkdir(parents=True, exist_ok=True)
        inp = scratch / "codec3_in.txt"
        outp = scratch / "codec3_out.txt"
        inp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if outp.exists():
            outp.unlink()
        cmd = f'cmd /c ""{self.exe}" < "{inp}" > "{outp}" 2>&1"'
        subprocess.run(cmd, shell=True, check=False)
        raw = outp.read_text(encoding="utf-8", errors="replace").splitlines()
        out = []
        for line in raw:
            parts = line.split("\t")
            if len(parts) < 3:
                raise RuntimeError(f"codec3 bad response: {line[:160]}")
            out.append((parts[0], int(parts[1]) if parts[1].isdigit() else 0, parts[2]))
        if len(out) != len(pairs):
            raise RuntimeError(f"codec3 returned {len(out)} lines for {len(pairs)} messages")
        return out


# ---------------------------------------------------------------------------
# Prompt assembly -- the contract the mock parser expects
# ---------------------------------------------------------------------------

def set_pool_limit(n):
    """Mirror --pool on the harness side.

    The engine's pool decides which tools can be SELECTED, but the prompt the
    model sees is assembled here from TOOLS. Limiting only one side would make
    them disagree: the recorded prompt_tokens would describe a different tool
    set than the one the engine chose from, and every comparison would be
    measuring an inconsistency rather than a policy.
    """
    global TOOLS
    if n > 0:
        TOOLS = TOOLS[:n]


def build_system_prompt(selected, mode):
    lines = ["You are a multi-agent mobile assistant. Available tools:"]
    for t in TOOLS:
        lines.append(f"- {t['name']}: {t['desc']} | params: {' '.join(t['params'])}")
    lines.append("")
    lines.append("Full schemas:")
    for t in TOOLS:
        # In budget mode only the selected tools expose a full schema; the rest
        # remain visible by summary alone. That asymmetry is the whole point.
        if mode == "eager" or t["name"] in selected:
            lines.append("FULL_SCHEMA: " + json.dumps(t["schema"], ensure_ascii=False))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Model call
# ---------------------------------------------------------------------------

def build_openai_tools(selected, mode):
    """Tool declarations in the OpenAI `tools` format.

    A real endpoint only emits `tool_calls` when it is told which functions
    exist. The budget arm advertises only the tools whose full schema was
    injected, mirroring the mock's rule that a tool without a full schema
    cannot be called -- otherwise the compression decision would stop being
    measurable.
    """
    out = []
    for t in TOOLS:
        if mode != "eager" and t["name"] not in selected:
            continue
        schema = t["schema"]["inputSchema"]
        out.append({
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["desc"],
                "parameters": schema,
            },
        })
    return out


def _extract_call(response):
    """Return (name, arguments_dict, source) from a chat completion.

    source is `native` when the endpoint produced standard tool_calls, and
    `text` when the call had to be recovered from the message body (small local
    models often answer in JSON instead of using the tools channel).
    """
    choice = (response.get("choices") or [{}])[0] or {}
    msg = choice.get("message") or {}
    calls = msg.get("tool_calls") or []
    if calls:
        fn = calls[0].get("function") or {}
        raw = fn.get("arguments") or "{}"
        try:
            args = json.loads(raw) if isinstance(raw, str) else raw
        except json.JSONDecodeError:
            return fn.get("name") or "", None, "native"
        return fn.get("name") or "", args, "native"

    text = (msg.get("content") or "").strip()
    if not text:
        return "", None, "none"
    # Tolerate markdown fences around the JSON object.
    if "```" in text:
        parts = text.split("```")
        for part in parts:
            part = part.strip()
            if part.startswith("json"):
                part = part[4:].strip()
            if part.startswith("{"):
                text = part
                break
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return "", None, "none"
    try:
        obj = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return "", None, "none"
    name = obj.get("tool") or obj.get("name") or obj.get("function") or ""
    args = obj.get("arguments") or obj.get("args") or {}
    return name, args if isinstance(args, dict) else None, "text"


def call_model(base_url, model, messages, tools=None, timeout=120, seed=None):
    body = {"model": model, "messages": messages, "temperature": 0}
    if seed is not None:
        # Ollama's OpenAI-compatible endpoint accepts `seed` at the top level;
        # the `options` spelling is the native API's. Sending both keeps the
        # seed effective across Ollama versions and is ignored by other
        # OpenAI-compatible servers that do not know it.
        body["seed"] = seed
        body["options"] = {"seed": seed}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    payload = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def verify(response, task):
    choices = response.get("choices") or []
    if not choices:
        return False, "no choices"
    msg = choices[0].get("message") or {}
    calls = msg.get("tool_calls") or []
    if not calls:
        return False, "no tool call"
    fn = calls[0].get("function") or {}
    name = fn.get("name")
    if name != task["gold_tool"]:
        return False, f"wrong tool: {name}"
    try:
        args = json.loads(fn.get("arguments") or "{}")
    except json.JSONDecodeError:
        return False, "arguments not valid json"
    missing = [a for a in task["required_args"] if a not in args]
    if missing:
        return False, "missing args: " + ",".join(missing)
    return True, "ok"


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------

PROMPT_MODE_SUFFIX = (
    "\n\nRespond with ONLY a JSON object, no prose and no markdown:\n"
    '{"tool": "<tool name>", "arguments": {<parameter>: <value>, ...}}\n'
    "Use one of the tools listed above."
)


def run_once(task, mode, engine, dec, urls, model, net, budget,
             tool_mode="auto", model_name="", seed=None, raw_dir=None, raw_meta=None):
    system = build_system_prompt(dec["selected"], mode)
    tools = None
    if tool_mode in ("native", "auto"):
        # A mock endpoint ignores `tools` and answers with tool_calls anyway.
        tools = build_openai_tools(dec["selected"], mode)
    if tool_mode == "prompt":
        system += PROMPT_MODE_SUFFIX
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": task["utterance"]},
    ]
    url = urls["cloud"] if dec["route"] == "cloud" else urls["edge"]

    raw_calls = []
    t0 = time.perf_counter()
    error = ""
    try:
        response = call_model(url, model, messages, tools=tools, seed=seed)
        raw_calls.append({"stage": "first",
                          "request": {"messages": messages, "tools": tools},
                          "response": response})
    except Exception as exc:  # noqa: BLE001 - surfaced into the record
        response = {}
        error = f"{type(exc).__name__}: {exc}"
        raw_calls.append({"stage": "first",
                          "request": {"messages": messages, "tools": tools},
                          "error": error})
    latency_ms = (time.perf_counter() - t0) * 1000.0

    call_source = "none"
    if error:
        ok, detail = False, "request failed"
    else:
        name, args, call_source = _extract_call(response)
        if tool_mode == "auto" and call_source == "none":
            # The endpoint took the tools but answered in prose; ask once more
            # with the JSON contract, which is what small local models follow.
            try:
                messages[0]["content"] = system + PROMPT_MODE_SUFFIX
                retry = call_model(url, model, messages, tools=None, seed=seed)
                raw_calls.append({"stage": "retry",
                                  "request": {"messages": messages, "tools": None},
                                  "response": retry})
                rname, rargs, rsource = _extract_call(retry)
                if rsource != "none":
                    response = retry
                    name, args, call_source = rname, rargs, "text"
            except Exception:  # noqa: BLE001 - keep the first response
                pass
        if call_source == "none":
            ok, detail = False, "no tool call"
        elif name != task["gold_tool"]:
            ok, detail = False, f"wrong tool: {name}"
        elif args is None:
            ok, detail = False, "arguments not valid json"
        else:
            missing = [a for a in task["required_args"] if a not in args]
            ok = not missing
            detail = "ok" if ok else "missing args: " + ",".join(missing)
    usage = response.get("usage") or {}
    sim = response.get("x_sim") or {}
    finish = ((response.get("choices") or [{}])[0] or {}).get("finish_reason", "") or ""

    rec = {
        "task_id": task["id"],
        "gold_tool": task["gold_tool"],
        "mode": mode,
        "net": net["name"],
        "route": dec["route"],
        "msg_form": dec["msg_form"],
        "tool_strategy": dec["tool_strategy"],
        "engine_tool_tokens": dec["tool_tokens"],
        # Actual schemas exposed. `top_k` is the selector; `k_used` is what the
        # engine did with it (alpha can collapse a selector to fewer tools).
        "k_used": dec["k_used"],
        "task_kind": task.get("kind", ""),
        "split": task.get("split", ""),
        "taskset": task.get("taskset", ""),
        "seed": seed if seed is not None else "",
        "selected_tools": "|".join(dec["selected"]),
        "gold_in_selected": task["gold_tool"] in dec["selected"],
        "prompt_tokens": usage.get("prompt_tokens", 0),
        "completion_tokens": usage.get("completion_tokens", 0),
        "latency_ms": round(latency_ms, 2),
        "cloud_calls": 1 if dec["route"] == "cloud" else 0,
        "success": ok,
        "detail": detail,
        "arg_source": sim.get("arg_source", ""),
        "tool_mode": tool_mode,
        "call_source": call_source,
        "model_name": model_name or model,
        "finish_reason": finish,
        "engine_reason": dec["reason"],
        "error": error,
    }
    if raw_dir:
        raw_path = Path(raw_dir)
        raw_path.mkdir(parents=True, exist_ok=True)
        meta = dict(raw_meta or {})
        meta.update({"task_id": task["id"], "seed": seed, "model": model,
                     "success": ok, "detail": detail, "error": error})
        stem = "_".join(str(meta.get(k, "") or "na") for k in
                        ("model", "seed", "top_k", "util", "task_id"))
        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem)[:160]
        (raw_path / (stem + ".json")).write_text(
            json.dumps({"meta": meta, "calls": raw_calls}, ensure_ascii=False),
            encoding="utf-8")
    return rec


# ---------------------------------------------------------------------------
# Multi-turn agent loop (planner -> executor -> verifier)
#
# This is what makes the message-representation decision observable. The single
# step loop only ever measures tool-context compression; here the scheduler's
# chosen `msgForm` is applied to the *inter-agent* messages, and the verifier has
# to find the tool arguments inside the message it receives. A representation
# that loses those arguments therefore shows up as a verification failure rather
# than as an invisible cost.
# ---------------------------------------------------------------------------

GENERIC_EXECUTOR_SYS = (
    "You are the executor in a three-agent mobile assistant chain. You receive "
    "one instruction and must carry it out. Reply with exactly 'EXECUTED: ', "
    "then the tool name, then a JSON object containing every parameter name and "
    "value you received. Do not omit, rename or summarise parameters."
)

GENERIC_VERIFIER_SYS = (
    "You are the verifier in a three-agent mobile assistant chain. Decide "
    "whether the message contains every required argument name listed below. "
    "Reply with exactly 'VERDICT: OK' if all are present, otherwise reply "
    "'VERDICT: FAIL missing=<comma-separated missing names>'.\nREQUIRED_ARGS: "
)

# Prompt v2. The v1 verifier prompt left 1/30 false negatives on 7B and was
# unusable on 3B; both models read the checklist more reliably when told how
# to search (case-insensitive, anywhere in the message, no value checking) and
# when the answer format is pinned to the first line.
GENERIC_EXECUTOR_SYS_V2 = (
    "You are the executor in a three-agent mobile assistant chain.\n"
    "The user message is an instruction that contains a tool call with its "
    "parameters.\n"
    "Reply on one line, exactly:\n"
    "EXECUTED: <tool name> {<all parameters as a JSON object>}\n"
    "Copy every parameter name and value verbatim; never omit, rename or "
    "summarise a parameter."
)

GENERIC_VERIFIER_SYS_V2 = (
    "You are the verifier in a three-agent mobile assistant chain.\n"
    "You receive one message. Below is a list of required argument names.\n"
    "Task: for EACH required name, check whether that exact name appears "
    "anywhere in the message (case-insensitive; it may be inside JSON, after "
    "a comma, or in a REQ: header). Do not judge the values, only the names.\n"
    "If every name is present, your first line must be exactly: VERDICT: OK\n"
    "If any name is absent, your first line must be exactly: "
    "VERDICT: FAIL missing=<comma-separated absent names>\n"
    "Do not write anything before the verdict line.\nREQUIRED_ARGS: "
)


def run_multiturn(task, mode, engine, dec, urls, model, net, summary_budget=40,
                  msg_mode="legacy", tool_mode="mock", mt_prompt="v2",
                  tokens_left=None, seed=None):
    # `tool_mode == "mock"` is the historical path and must stay byte-identical:
    # no `tools` field, the original ROLE prompts, and the original parsing.
    real = tool_mode != "mock"
    planner_sys = build_system_prompt(dec["selected"], mode) + "\nROLE: planner"
    tools = None
    if real:
        planner_sys = build_system_prompt(dec["selected"], mode)
        if tool_mode in ("native", "auto"):
            tools = build_openai_tools(dec["selected"], mode)
        if tool_mode == "prompt":
            planner_sys += PROMPT_MODE_SUFFIX
    url = urls["cloud"] if dec["route"] == "cloud" else urls["edge"]
    form = dec["msg_form"]
    required = list(task["required_args"])

    tok = 0
    ctok = 0
    lat = 0.0
    t0 = time.perf_counter()
    try:
        r1 = call_model(url, model, [{"role": "system", "content": planner_sys},
                                     {"role": "user", "content": task["utterance"]}],
                        tools=tools, seed=seed)
    except Exception as exc:
        return {"task_id": task["id"], "mode": mode, "net": net["name"], "msg_form": form,
                "summary_budget": summary_budget, "msg_mode": msg_mode,
                "required_args": ",".join(required),
                "success": False, "detail": f"planner call failed: {exc}",
                "prompt_tokens": 0, "completion_tokens": 0}
    lat += (time.perf_counter() - t0) * 1000
    tok += (r1.get("usage") or {}).get("prompt_tokens", 0)
    ctok += (r1.get("usage") or {}).get("completion_tokens", 0)

    cs1 = ""
    if real:
        name, args, cs1 = _extract_call(r1)
        if tool_mode == "auto" and cs1 == "none":
            # Same one-shot JSON retry as the single-step path: small local
            # models often answer in prose even when tools are advertised.
            try:
                retry = call_model(url, model, [
                    {"role": "system", "content": planner_sys + PROMPT_MODE_SUFFIX},
                    {"role": "user", "content": task["utterance"]}], seed=seed)
                rname, rargs, rsource = _extract_call(retry)
                if rsource != "none":
                    r1 = retry
                    name, args, cs1 = rname, rargs, "text"
            except Exception:  # noqa: BLE001 - keep the first response
                pass
        tool = name
        args_json = json.dumps(args or {}, ensure_ascii=False) if args is not None else ""
    else:
        calls = (r1.get("choices") or [{}])[0].get("message", {}).get("tool_calls") or []
        tool = calls[0]["function"]["name"] if calls else ""
        args_json = (calls[0]["function"].get("arguments") if calls else "") or "{}"

    # The message representation is decided twice -- once as the scheduler's
    # budget-utilisation hint (`form`), and once here on the real payload. The
    # `auto` arm ignores the hint and lets the codec compare actual costs; the
    # `guaranteed` arm keeps the hint but enforces the required-argument
    # contract. Legacy reproduces the historical behaviour byte for byte.
    if msg_mode == "legacy":
        msg1, c1 = engine.codec_batch(
            [(form, summary_budget, "planner", "executor", "instruction", args_json)])[0]
        form1 = form
    elif msg_mode == "budget" and tokens_left is not None:
        # Split the remaining budget between the two hops; the first hop gets
        # half, the second gets whatever is left after the first render.
        msg1, c1, form1 = engine.codec3_batch(
            [("auto", summary_budget, "planner", "executor", "instruction",
              required, max(1, tokens_left // 2), args_json)])[0]
    else:
        asked = form if msg_mode == "guaranteed" else (
            "auto_lossless" if msg_mode == "lossless" else "auto")
        msg1, c1, form1 = engine.codec2_batch(
            [(asked, summary_budget, "planner", "executor", "instruction",
              required, args_json)])[0]

    if not real:
        exec_sys = "ROLE: executor"
    else:
        exec_sys = GENERIC_EXECUTOR_SYS_V2 if mt_prompt == "v2" else GENERIC_EXECUTOR_SYS
    t0 = time.perf_counter()
    if real:
        try:
            r2 = call_model(urls["edge"], model,
                            [{"role": "system", "content": exec_sys},
                             {"role": "user", "content": msg1}], seed=seed)
        except Exception as exc:  # noqa: BLE001 - recorded, not raised
            return {"task_id": task["id"], "gold_tool": task["gold_tool"], "mode": mode,
                    "net": net["name"], "route": dec["route"], "msg_form": form,
                    "summary_budget": summary_budget, "msg_mode": msg_mode,
                    "required_args": ",".join(required),
                    "success": False, "tool_correct": tool == task["gold_tool"],
                    "detail": f"executor call failed: {exc}", "error": str(exc),
                    "prompt_tokens": tok, "completion_tokens": ctok,
                    "tool_mode": tool_mode, "mt_prompt": "generic"}
    else:
        r2 = call_model(urls["edge"], model, [{"role": "system", "content": exec_sys},
                                              {"role": "user", "content": msg1}], seed=seed)
    lat += (time.perf_counter() - t0) * 1000
    tok += (r2.get("usage") or {}).get("prompt_tokens", 0)
    ctok += (r2.get("usage") or {}).get("completion_tokens", 0)
    if real:
        msg2_obj = (r2.get("choices") or [{}])[0].get("message") or {}
        exec_out = msg2_obj.get("content") or ""
        if not exec_out.strip() and msg2_obj.get("tool_calls"):
            fn = msg2_obj["tool_calls"][0].get("function") or {}
            exec_out = f"{fn.get('name', '')} {fn.get('arguments', '')}"
    else:
        exec_out = (r2.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    exec_args_ok = all(a in exec_out for a in required)

    if msg_mode == "legacy":
        msg2, c2 = engine.codec_batch(
            [(form, summary_budget, "executor", "verifier", "result", exec_out)])[0]
        form2 = form
    elif msg_mode == "budget" and tokens_left is not None:
        remaining = max(1, tokens_left - c1)
        msg2, c2, form2 = engine.codec3_batch(
            [("auto", summary_budget, "executor", "verifier", "result",
              required, remaining, exec_out)])[0]
    else:
        asked = form if msg_mode == "guaranteed" else (
            "auto_lossless" if msg_mode == "lossless" else "auto")
        msg2, c2, form2 = engine.codec2_batch(
            [(asked, summary_budget, "executor", "verifier", "result",
              required, exec_out)])[0]

    if real:
        vr = GENERIC_VERIFIER_SYS_V2 if mt_prompt == "v2" else GENERIC_VERIFIER_SYS
        verifier_sys = vr + ", ".join(task["required_args"])
    else:
        verifier_sys = "ROLE: verifier\nREQUIRED_ARGS: " + ", ".join(task["required_args"])
    t0 = time.perf_counter()
    if real:
        try:
            r3 = call_model(urls["edge"], model,
                            [{"role": "system", "content": verifier_sys},
                             {"role": "user", "content": msg2}], seed=seed)
        except Exception as exc:  # noqa: BLE001 - recorded, not raised
            return {"task_id": task["id"], "gold_tool": task["gold_tool"], "mode": mode,
                    "net": net["name"], "route": dec["route"], "msg_form": form,
                    "summary_budget": summary_budget, "msg_mode": msg_mode,
                    "required_args": ",".join(required),
                    "success": False, "tool_correct": tool == task["gold_tool"],
                    "detail": f"verifier call failed: {exc}", "error": str(exc),
                    "prompt_tokens": tok, "completion_tokens": ctok,
                    "tool_mode": tool_mode, "mt_prompt": "generic",
                    "exec_args_ok": exec_args_ok}
    else:
        r3 = call_model(urls["edge"], model, [{"role": "system", "content": verifier_sys},
                                              {"role": "user", "content": msg2}], seed=seed)
    lat += (time.perf_counter() - t0) * 1000
    tok += (r3.get("usage") or {}).get("prompt_tokens", 0)
    ctok += (r3.get("usage") or {}).get("completion_tokens", 0)
    verdict = (r3.get("choices") or [{}])[0].get("message", {}).get("content") or ""

    tool_ok = tool == task["gold_tool"]
    if real:
        verified = re.match(r"^\s*VERDICT:\s*OK\b", verdict.strip()) is not None
    else:
        verified = "VERDICT: OK" in verdict
    out = {
        "task_id": task["id"], "gold_tool": task["gold_tool"], "mode": mode,
        "net": net["name"], "route": dec["route"], "msg_form": form,
        "summary_budget": summary_budget,
        "tool_strategy": dec["tool_strategy"], "selected_tools": "|".join(dec["selected"]),
        "gold_in_selected": task["gold_tool"] in dec["selected"],
        "tool_correct": tool_ok, "codec_tokens": c1 + c2, "prompt_tokens": tok,
        "completion_tokens": ctok,
        "msg_mode": msg_mode, "required_args": ",".join(required),
        "codec_form": form1, "codec_form2": form2,
        "codec_tokens1": c1, "codec_tokens2": c2,
        "latency_ms": round(lat, 2), "cloud_calls": 1 if dec["route"] == "cloud" else 0,
        "success": bool(tool_ok and verified), "detail": verdict.strip()[:100],
        "engine_reason": dec["reason"], "error": "",
    }
    if real:
        # Attribution fields only exist on the real-model path, so the mock
        # runs.csv keeps its historical header exactly. `msg2_has_args` is a
        # deterministic check of what the verifier was actually shown, which
        # separates a representation loss from a verifier mistake.
        msg2_has_args = all(a in msg2 for a in required)
        out.update({
            "seed": seed if seed is not None else "",
            "split": task.get("split", ""),
            "taskset": task.get("taskset", ""),
            "mt_prompt_version": mt_prompt,
            "verified": verified,
            "call_source_planner": cs1,
            "mt_prompt": "generic",
            "exec_args_ok": exec_args_ok,
            "msg2_has_args": msg2_has_args,
            "codec_lost": bool(exec_args_ok and not msg2_has_args),
            "verify_false_neg": bool(msg2_has_args and not verified),
        })
    return out


# ---------------------------------------------------------------------------
# Experiment driver
# ---------------------------------------------------------------------------

def _normalize_argv(argv):
    """Let `--ks -50,0,1,3,5,8` parse without an equals sign.

    Negative selectors are meaningful here (they encode a threshold percentage),
    but argparse treats a token like `-50,0,...` as an option rather than a
    value, so `--ks -50,0,1,3,5,8` fails with "expected one argument". Silently
    requiring `--ks=` is a trap: the commands quoted in the docs would not run
    when copied. Merging the two tokens makes both spellings work.
    """
    out, i = [], 0
    negative_value_flags = ("--ks", "--utils", "--summary-budgets")
    while i < len(argv):
        tok = argv[i]
        follows = (i + 1 < len(argv)) and re.match(r"^-\d", argv[i + 1])
        if (tok in negative_value_flags) and follows:
            out.append(tok + "=" + argv[i + 1])
            i += 2
            continue
        out.append(tok)
        i += 1
    return out


def main():
    ap = argparse.ArgumentParser(description="context-budget scheduler experiment harness")
    ap.add_argument("--engine", default=str(DEFAULT_ENGINE))
    ap.add_argument("--edge-url", default="http://127.0.0.1:8100/v1")
    ap.add_argument("--cloud-url", default="http://127.0.0.1:8100/v1")
    ap.add_argument("--model", default="mock-small-model")
    # How the model is asked for a tool call. `native` uses the OpenAI `tools`
    # channel; `prompt` asks for a JSON object in the message body; `auto`
    # tries native and falls back to the JSON contract when the endpoint
    # answers in prose (common for small local models).
    # Default None so each path can pick its own default: single-step runs use
    # `auto` (native tools with a JSON retry), multi-turn keeps `mock` unless
    # the user opts into a real endpoint.
    ap.add_argument("--tool-mode", default=None,
                    help="native|prompt|auto|mock; single-step defaults to auto, "
                         "multi-turn defaults to mock")
    ap.add_argument("--token-cap", type=int, default=8000)
    ap.add_argument("--cloud-cap", type=int, default=10)
    ap.add_argument("--modes", default="eager,budget")
    ap.add_argument("--nets", default="wifi,weak_lan,weak_nolan")
    # Budget pressure is a first-class experimental variable, not a constant.
    # The scheduler keeps the eager (all-schemas) context while headroom looks
    # ample, so a single mid-episode point would never exercise two-stage
    # injection and the two arms would measure identically.
    ap.add_argument("--utils", default="0.25,0.55,0.85",
                    help="fraction of the token budget already spent")
    # top-k is the direct knob between how much context is compressed and how
    # likely the correct tool survives retrieval, so it is a swept variable.
    # k=0 selects the scheduler's ADAPTIVE policy, which derives k from the
    # remaining budget -- the point being to test whether a joint policy beats
    # the best fixed value.
    # Negative values select the score-driven adaptive policy and encode the
    # threshold as a percentage of the top score (-50 is the paper's method);
    # 0 selects the budget-driven policy, which is a reported baseline; positive
    # values pin k to reproduce the fixed-k baselines.
    ap.add_argument("--ks", default="3",
                    help="top-k selectors: <0 score-driven (|k|=alpha%%), "
                         "0 budget-driven baseline, >0 fixed k")
    # The pool is compiled into the Cangjie engine; the harness mirrors it in
    # TOOLS. --pool limits both so the early five-tool experiment (whose data
    # the paper reports) stays reproducible after the pool grew to fifteen.
    ap.add_argument("--pool", type=int, default=0,
                    help="restrict the tool pool to its first N tools (0 = all)")
    ap.add_argument("--limit", type=int, default=0, help="cap tasks per profile (0 = all)")
    ap.add_argument("--tasks", default="en", choices=("en", "zh", "hard", "para"),
                    help="task set: en | zh | hard (docs/21 evaluation set)")
    ap.add_argument("--taskset", default="",
                    help="path to a JSON task list (overrides --tasks); each item has "
                         "id, utterance, gold_tool, required_args, difficulty, split")
    ap.add_argument("--seed", type=int, default=None,
                    help="sampling seed passed to Ollama and recorded per run")
    ap.add_argument("--raw-dir", default="",
                    help="if set, dump each request/response transcript as JSON")
    ap.add_argument("--policy", default="",
                    help="engine policy flags: tie,lowsignal,elbow,squeeze")
    ap.add_argument("--semantic", action="store_true",
                    help="blend Ollama embedding similarity into the retrieval score")
    ap.add_argument("--sem-weight", type=int, default=50,
                    help="0..100, share of the blended score taken by semantics")
    ap.add_argument("--multiturn", action="store_true",
                    help="run the planner->executor->verifier loop so the message "
                         "representation decision becomes observable")
    # Which rendering contract the two inter-agent hops use. `legacy` is the
    # historical behaviour (summary truncates and may lose required names);
    # `guaranteed` keeps the scheduler's form but re-attaches required names;
    # `auto` lets the codec pick the cheapest form on the real payload.
    ap.add_argument("--msg-mode", default="legacy",
                    help="legacy|guaranteed|auto|lossless|budget (comma-separated; needs "
                         "--multiturn). `lossless` never truncates -- use it when "
                         "the next hop is a model, not a substring checker")
    # The character budget of the truncating `summary` form. Sweeping it turns
    # "summary is dominated" from a single observation into a regularity: the
    # claim is only interesting if it holds at every budget, not at one value.
    ap.add_argument("--mt-prompt", default="v2",
                    help="v1|v2 — real-model executor/verifier prompts (multi-turn)")
    ap.add_argument("--summary-budgets", default="40",
                    help="comma-separated character budgets for the summary form")
    ap.add_argument("--out", default=str(HERE / "results"))
    args = ap.parse_args(_normalize_argv(sys.argv[1:]))

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    engine = DecisionEngine(Path(args.engine), args.pool)
    set_pool_limit(args.pool)
    urls = {"edge": args.edge_url, "cloud": args.cloud_url}
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    nets = [NET_PROFILES[n.strip()] for n in args.nets.split(",") if n.strip()]
    utils = [float(u) for u in args.utils.split(",") if u.strip()]
    ks = [int(k) for k in args.ks.split(",") if k.strip()]
    budgets = [int(b) for b in args.summary_budgets.split(",") if b.strip()]
    msg_modes = [m.strip() for m in args.msg_mode.split(",") if m.strip()]
    bad_modes = [m for m in msg_modes
                 if m not in ("legacy", "guaranteed", "auto", "lossless", "budget")]
    if bad_modes:
        ap.error(f"unknown --msg-mode {bad_modes}; choose legacy|guaranteed|auto|lossless|budget")
    if any(m != "legacy" for m in msg_modes) and not args.multiturn:
        ap.error("--msg-mode guaranteed/auto only applies with --multiturn")
    task_set = {"zh": TASKS_ZH, "hard": TASKS_HARD, "para": TASKS_PARA}.get(
        args.tasks, TASKS)
    if args.taskset:
        raw_tasks = json.loads(Path(args.taskset).read_text(encoding="utf-8"))
        if isinstance(raw_tasks, dict):
            raw_tasks = raw_tasks.get("tasks", [])
        task_set = [{
            "id": t.get("id", f"task{i}"),
            "utterance": t["utterance"],
            "gold_tool": t["gold_tool"],
            "required_args": t.get("required_args", []),
            "difficulty": float(t.get("difficulty", 0.5)),
            "split": t.get("split", ""),
            "kind": t.get("kind", ""),
            "taskset": t.get("taskset", ""),
        } for i, t in enumerate(raw_tasks)]
    tasks = task_set[: args.limit] if args.limit else task_set
    sem_verbs = []
    if args.semantic:
        import embed_tools
        data = embed_tools.load()
        vecs = []
        for t in tasks:
            v = embed_tools.semantic_vector(t["utterance"], data)
            vecs.append(",".join(str(x) for x in v))
        sem_verbs = [f"semq|{args.sem_weight}|" + ";".join(vecs)]

    records = []
    for mode in modes:
        for tier, rtt, metered, lan in nets:
            net = {"name": f"{tier}{'_lan' if lan else '_nolan'}", "tier": tier,
                   "rtt": rtt, "metered": metered, "lan": lan}
            for util in utils:
                budget = {"spent": int(args.token_cap * util), "cap": args.token_cap,
                          "cloud_left": args.cloud_cap}
                for top_k in ks:
                    for sb in budgets:
                        requests = [{
                            "difficulty": t["difficulty"], "tier": net["tier"], "rtt_ms": net["rtt"],
                            "metered": net["metered"], "lan": net["lan"],
                            "tokens_spent": budget["spent"], "token_cap": budget["cap"],
                            "cloud_calls_left": budget["cloud_left"], "mode": mode,
                            "top_k": top_k, "query": t["utterance"],
                        } for t in tasks]

                        pre = ([f"policy|{args.policy}"] if args.policy else []) + sem_verbs
                        if "squeeze" in args.policy:
                            # Reserve a sixth of the remaining budget for the
                            # message, capped, instead of the 8-token floor.
                            left = budget["cap"] - budget["spent"]
                            pre = pre + [f"reserve|{max(8, min(128, left // 6))}"]
                        decisions = engine.plan_batch(requests, pre_verbs=pre)
                        for mm in msg_modes:
                            for task, dec in zip(tasks, decisions):
                                if "error" in dec:
                                    records.append({"task_id": task["id"], "mode": mode,
                                                    "net": net["name"],
                                                    "budget_util": util, "top_k": top_k,
                                                    "summary_budget": sb, "msg_mode": mm,
                                                    "error": dec["error"], "success": False})
                                    continue
                                if args.multiturn:
                                    rec = run_multiturn(task, mode, engine, dec, urls,
                                                        args.model, net, sb, mm,
                                                        tool_mode=args.tool_mode or "mock",
                                                        mt_prompt=args.mt_prompt,
                                                        tokens_left=budget["cap"] - budget["spent"],
                                                        seed=args.seed)
                                else:
                                    rec = run_once(task, mode, engine, dec, urls,
                                                   args.model, net, budget,
                                                   tool_mode=args.tool_mode or "auto",
                                                   seed=args.seed,
                                                   raw_dir=args.raw_dir or None,
                                                   raw_meta={"top_k": top_k, "util": util,
                                                             "mode": mode, "net": net["name"]})
                                rec["budget_util"] = util
                                rec["top_k"] = top_k
                                rec["summary_budget"] = sb
                                records.append(rec)
                            print(f"[harness] {mode:>6} / {net['name']:<11} / util={util:<4} / "
                                  f"k={top_k:<2} / sumBudget={sb:<4} / {mm:<10} "
                                  f"{len(tasks):>3} runs", flush=True)

    # ---- persist raw records ----
    csv_path = outdir / "runs.csv"
    fields = sorted({k for r in records for k in r})
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in records:
            w.writerow(r)

    # ---- aggregate ----
    summary = {}
    for r in records:
        key = (r.get("mode"), r.get("net"), r.get("budget_util"), r.get("top_k"),
               r.get("summary_budget"), r.get("msg_mode"))
        summary.setdefault(key, []).append(r)

    rows = []
    for (mode, net, util, k, sb, mm), rs in sorted(
            summary.items(),
            key=lambda kv: (kv[0][0], kv[0][1], kv[0][2] or 0, kv[0][3] or 0,
                            kv[0][4] or 0, kv[0][5] or "")):
        n = len(rs)
        succ = sum(1 for r in rs if r.get("success"))
        ptoks = [r.get("prompt_tokens", 0) for r in rs]
        lat = [r.get("latency_ms", 0.0) for r in rs]
        routes = {}
        for r in rs:
            routes[r.get("route")] = routes.get(r.get("route"), 0) + 1
        strategies = {}
        for r in rs:
            strategies[r.get("tool_strategy")] = strategies.get(r.get("tool_strategy"), 0) + 1
        forms = {}
        for r in rs:
            forms[r.get("msg_form")] = forms.get(r.get("msg_form"), 0) + 1
        codec_forms = {}
        for r in rs:
            if r.get("codec_form"):
                codec_forms[r.get("codec_form")] = codec_forms.get(r.get("codec_form"), 0) + 1
        ctoks = [r.get("codec_tokens") for r in rs if r.get("codec_tokens") is not None]
        kused = [r.get("k_used") for r in rs if r.get("k_used") is not None]
        etoks = [r.get("engine_tool_tokens") for r in rs
                 if r.get("engine_tool_tokens") is not None]
        rows.append({
            "mode": mode, "net": net, "budget_util": util, "top_k": k,
            "summary_budget": sb, "msg_mode": mm, "runs": n,
            "success_rate": round(succ / n, 4) if n else 0.0,
            "mean_k_used": round(statistics.mean(kused), 3) if kused else 0.0,
            "mean_engine_tool_tokens": round(statistics.mean(etoks), 1) if etoks else 0.0,
            "mean_prompt_tokens": round(statistics.mean(ptoks), 1) if ptoks else 0.0,
            "mean_latency_ms": round(statistics.mean(lat), 2) if lat else 0.0,
            "cloud_calls": sum(r.get("cloud_calls", 0) for r in rs),
            "gold_retrieved_rate": round(
                sum(1 for r in rs if r.get("gold_in_selected")) / n, 4) if n else 0.0,
            "routes": json.dumps(routes, ensure_ascii=False),
            "strategies": json.dumps(strategies, ensure_ascii=False),
            "forms": json.dumps(forms, ensure_ascii=False),
            "codec_forms": json.dumps(codec_forms, ensure_ascii=False),
            "mean_codec_tokens": round(statistics.mean(ctoks), 1) if ctoks else 0.0,
        })

    sum_path = outdir / "summary.csv"
    with sum_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ["mode"])
        w.writeheader()
        for r in rows:
            w.writerow(r)

    json_path = outdir / "summary.json"
    json_path.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")

    # ---- print ----
    print()
    hdr = (f"{'mode':<7} {'net':<12} {'util':>5} {'k':>3} {'sb':>4} {'msg':<10} {'runs':>5} "
           f"{'succ':>7} {'prompt_tok':>11} "
           f"{'lat_ms':>9} {'cloud':>6} {'gold_ret':>9}  routes / strategies / forms")
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        print(f"{r['mode']:<7} {r['net']:<12} {r['budget_util']:>5} {r['top_k']:>3} "
              f"{r['summary_budget']:>4} {str(r['msg_mode'] or ''):<10} {r['runs']:>5} "
              f"{r['success_rate']:>7.3f} {r['mean_prompt_tokens']:>11.1f} "
              f"{r['mean_latency_ms']:>9.2f} {r['cloud_calls']:>6} "
              f"{r['gold_retrieved_rate']:>9.3f}  {r['routes']} {r['strategies']} {r['forms']}")

    print(f"\n[harness] raw     -> {csv_path}")
    print(f"[harness] summary -> {sum_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
