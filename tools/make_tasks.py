#!/usr/bin/env python3
"""
导出任务集到 tasks/：taskbank_v1.json（100 条）+ hard_set_v1.json + zh_set_v1.json。

数据来源：experiments/experiment.py 里的 TASKS（30）/ TASKS_ZH（30）/ TASKS_HARD（32），
外加本次新增的 8 条（补齐到 100）。

字段：
  id / utterance / gold_tool / required_args / difficulty
  + lang（en|zh）
  + split（dev|test）
  + source（self-authored）
  + annotator（谢东承）
  + kind（仅 hard 集有：nosignal|weak|ambiguous）

split 的划法（如实说明）：
  dev  = 30 条英文基础任务——α 阈值扫参用的就是同一批查询（docs/14 §8），不能当 held-out
  test = 中文 30 + hard 32 + 新增 8 = 70 条
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXP = ROOT / "experiments"
TASKS_DIR = ROOT / "tasks"

ANNOTATOR = "谢东承"
SOURCE = "self-authored"

# 8 条新增任务：补齐 100。覆盖原先未被当作 gold 的 8 个工具。
NEW_TASKS = [
    ("email.compose", ["to", "subject", "body"], 0.5,
     "send an email to my advisor about the weekly progress report"),
    ("map.navigate", ["place"], 0.2,
     "navigate to the railway station"),
    ("timer.set", ["minutes"], 0.2,
     "set a timer for fifteen minutes"),
    ("alarm.create", ["time"], 0.2,
     "create an alarm for six thirty tomorrow morning"),
    ("weather.query", ["city"], 0.2,
     "what is the weather like in Xi'an tomorrow"),
    ("translate.text", ["text", "target"], 0.5,
     "translate this sentence into Japanese"),
    ("clipboard.read", [], 0.2,
     "read the text on my clipboard"),
    ("battery.status", [], 0.2,
     "how much battery do I have left"),
]


def _load_module():
    """Import experiments/experiment.py without executing its CLI."""
    sys.path.insert(0, str(EXP))
    import experiment as E  # noqa: E402
    return E


def _base_records():
    E = _load_module()
    out = []
    for t in E.TASKS:
        out.append({
            **t,
            "lang": "en",
            "split": "dev",
            "source": SOURCE,
            "annotator": ANNOTATOR,
        })
    for t in E.TASKS_ZH:
        out.append({
            **t,
            "lang": "zh",
            "split": "test",
            "source": SOURCE,
            "annotator": ANNOTATOR,
        })
    for t in E.TASKS_HARD:
        out.append({
            **t,
            "lang": "en",
            "split": "test",
            "source": SOURCE,
            "annotator": ANNOTATOR,
        })
    return out


def main():
    base = _base_records()
    new = []
    for i, (gold, req, diff, utt) in enumerate(NEW_TASKS):
        new.append({
            "id": f"{gold}#new{i}",
            "utterance": utt,
            "gold_tool": gold,
            "required_args": req,
            "difficulty": diff,
            "lang": "en",
            "split": "test",
            "source": SOURCE,
            "annotator": ANNOTATOR,
        })

    bank = base + new
    # 去重检查
    ids = [t["id"] for t in bank]
    assert len(ids) == len(set(ids)), "duplicate ids"
    assert len(bank) == 100, len(bank)

    TASKS_DIR.mkdir(parents=True, exist_ok=True)

    def dump(name, tasks, extra=None):
        payload = {
            "version": "v1",
            "created": "2026-12-17",
            "count": len(tasks),
            "fields": ["id", "utterance", "gold_tool", "required_args", "difficulty",
                       "lang", "split", "source", "annotator", ("kind" if extra else None)],
            "tasks": tasks,
        }
        if extra:
            payload["note"] = extra
        p = TASKS_DIR / name
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"  [tasks] {name}: {len(tasks)} 条")

    dump("taskbank_v1.json", bank,
         "100 条 = 30 英文基础（dev）+ 30 中文 + 32 hard + 8 新增。"
         "dev 的 30 条曾用于 α 阈值扫参（docs/14 §8），不能当 held-out。")
    dump("hard_set_v1.json", [t for t in bank if t.get("kind")],
         "32 条困难任务（no-signal 12 / weak-gold 10 / ambiguous 10）。")
    dump("zh_set_v1.json", [t for t in bank if t.get("lang") == "zh"],
         "30 条中文任务（与英文基础集共用 5 个金标工具）。")

    print(f"  [tasks] 合计 {len(bank)} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
