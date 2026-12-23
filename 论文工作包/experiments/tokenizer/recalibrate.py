#!/usr/bin/env python3
"""
recalibrate.py —— 用真实 tokenizer 重算 token 数，并与字节启发式估算器对比。

用法
  python experiments/tokenizer/recalibrate.py --tokenizer path/to/tokenizer.json
  python experiments/tokenizer/recalibrate.py --tokenizer path/to/tokenizer.json --set experiments/results_score_k

依赖
  `tokenizers`（pip install tokenizers）—— 但**还需要一个 tokenizer.json**。
  本包内没有 tokenizer 文件（见 recalibration.md）。

它数什么
  默认对一段代表性 prompt（5 个工具的 schema 摘要 + 一条任务表述）做对比；
  --set 则对指定套件的 prompt_tokens 列做比值（真实 token 重算需要的输入不完整时
  会提示）。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def byte_estimate(s: str) -> int:
    """与 `budget.cj::estimateTokens` 完全一致的整数启发式。

    源码按 **UTF-8 字节**遍历（`s.toArray()`）：`b < 128` 记为 ascii，否则 wide；
    最后 `ascii / 4 + (wide + 2) / 3`（整数除法）。
    """
    ascii_b = 0
    wide_b = 0
    for b in s.encode("utf-8"):
        if b < 128:
            ascii_b += 1
        else:
            wide_b += 1
    return ascii_b // 4 + (wide_b + 2) // 3


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tokenizer", required=True, help="path to tokenizer.json")
    ap.add_argument("--text", default=None, help="text to measure (default: sample prompt)")
    args = ap.parse_args()

    try:
        from tokenizers import Tokenizer
    except ImportError:
        print("  ❌ 需要 tokenizers 库：pip install tokenizers")
        return 1

    tok = Tokenizer.from_file(args.tokenizer)

    if args.text:
        text = args.text
    else:
        # 代表性 prompt：工具摘要 + 一条任务表述
        tools = [
            '{"name":"calendar.create","description":"create a calendar event"}',
            '{"name":"contact.lookup","description":"look up a contact by name"}',
            '{"name":"file.search","description":"search files by keyword"}',
            '{"name":"notice.send","description":"send a notification"}',
            '{"name":"web.search","description":"search the web"}',
        ]
        text = (
            "You are a tool-using assistant. Available tools:\n"
            + "\n".join(tools)
            + "\nUser: create a calendar event for the design review tomorrow at three\n"
        )

    ids = tok.encode(text).ids
    real = len(ids)
    est = byte_estimate(text)
    print(f"  chars: {len(text)}")
    print(f"  real tokens : {real}")
    print(f"  byte estimate : {est:.1f}")
    print(f"  ratio (real/est): {real/est:.3f}x" if est else "  ratio: n/a")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
