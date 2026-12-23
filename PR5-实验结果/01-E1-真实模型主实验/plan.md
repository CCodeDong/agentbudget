# E1 真实模型主实验 · 计划（预注册，运行前写）

日期：2026-12-23
依据：`D:\桌面\实跑实验说明.md`（v2026-12-17）
执行环境：本机 Ollama（`qwen2.5-8k` / `qwen2.5-3b-8k`），Python 3.13（`D:\Anaconda3\python.exe`）

## 1. 目标

把论文 §6.9 的小规模真实模型复验（30 任务 × 1 seed × 2 模型）升级为
**多模型 × 多任务 × 3 seeds × 4 条件**，检验：

- 得分驱动 k（`-50`）vs 固定 k=3 的差异；
- 两个预算档（util 0.55 / 0.85）下是否一致；
- 错误类型（选错工具 / 缺参数 / 格式 / 请求失败）。

## 2. 设计（实际执行）

| 变量 | 值 |
|---|---|
| 模型 | `qwen2.5-8k`（7B, num_ctx 8192）、`qwen2.5-3b-8k`（3B, num_ctx 8192） |
| 第三个 API 模型 | **未做**（无 API key，留槽位） |
| 任务 | `tasks/taskbank_e1_adapted.json`：**104 条**（dev 30 + test 74） |
| seeds | 1, 2, 3（传给 Ollama `seed`，写入 runs.csv） |
| 条件 | `--modes budget --nets wifi --utils 0.55,0.85 --ks -50,3`（4 条件/任务） |
| 采样 | temperature 0，`--tool-mode auto` |
| 总运行数 | 2 × 104 × 3 × 4 = **2,496** |

### 与说明书的偏差（如实记录）

说明书假设 `论文工作包/` 内有 `tasks/taskbank_v1.json`（100 条，dev 30 + test 70）、
`tools/analyze_stats.py`、`tools/semantic_check.py`、`experiments/retrieval/`、
`experiments/tokenizer/`。**本工作区没有这个工作包，也没有 `taskbank_v1.json`**
（已在本机全盘按文件名搜索）。因此：

1. 任务集改用本仓库已有的四套任务集拼成 `taskbank_e1_adapted.json`：
   - dev 30 = 内置 `TASKS`（英文 30 条，即以前的 dev 口径）；
   - test 74 = `TASKS_HARD` 32 + `TASKS_PARA` 12 + `TASKS_ZH` 30。
   任务内容没有新编，全部来自现有代码；但 **不是说明书的 taskbank_v1**，
   test 集合的语言/难度构成也不同，报告中按 `taskset` 分开列。
2. `tools/analyze_stats.py` 不存在 → 在 `experiments/e1_real_models/analyze_stats.py`
   自写统计脚本（Wilson CI / McNemar / bootstrap / Cohen's h / Holm）。
3. `tools/semantic_check.py` 不存在 → 改用 `tools/reproduce.py --check` +
   直接运行 Cangjie 单测二进制作为回归检查。
4. E2（多轮消息表示）、E3（检索器泛化）、E4（tokenizer）、E5（公开 benchmark）
   本轮**不做**；E1 优先。
5. 第三模型 API 未做。

## 3. 主指标与次要指标

- **主指标**：任务成功率 `success`。
- **次要**：`prompt_tokens`、`gold_in_selected`、`k_used`、错误分类
  （`wrong tool` / `missing args` / `no tool call` / `arguments not valid json` / `request failed`）。
- 分 `split`（dev/test）与 `taskset`（en/hard/para/zh）报告，不混合。

## 4. 停止规则

- 按 7B → 3B 顺序跑；每完成一个 `(model, seed)` 检查 runs 行数 = 104 × 4 = 416，
  `error` 列保留、不删失败样本。
- 若某个模型出现大面积请求失败（> 10%），停止该模型并记录，不重跑覆盖。
- 全部跑完后一次性分析；中途不看结果改假设。

## 5. 未完成 / 缺口（运行后更新）

**已完成**：2 模型 × 104 任务 × 3 seeds × 4 条件 = **2,496 次**，六个
`runs/<tag>_seed<k>/runs.csv` 各 416 行；`error` 非空 **0 条**；原始转录在
`raw/`；统计表在 `summary/`（`analyze_stats.py` 生成）；回报见 `REPORT.md`。

**未完成 / 缺口**：

- 第三模型 API（无 key，未做）。
- E2（多轮消息表示）、E3（检索器泛化）、E4（tokenizer 重标定）、
  E5（公开 benchmark）：均未做。
- `论文工作包/` 缺失：`tasks/taskbank_v1.json` 不在本机 → 用现有四套任务集
  拼成 `tasks/taskbank_e1_adapted.json`（dev 30 + test 74 = 104），
  **不是原 taskbank**；`tools/analyze_stats.py` 不存在 → 本目录自写
  `analyze_stats.py`；`tools/semantic_check.py` 不存在 → 用
  `tools/reproduce.py --check` + Cangjie 单测代替。
- 任务集构成与说明书不同（test 含 hard/para/zh 三种），报告中已按 `taskset` 分列。

**主要结果**（详见 `summary/README.md` 与 `REPORT.md`）：8 个主比较
（2 模型 × dev/test × 2 util）的 McNemar 经 Holm 校正后**全部不显著**；
7B test 上 `-50` 略低于固定 k=3（−1.3 ~ −1.8 pp），3B test 上 `-50` 略高
（+2.7 ~ +4.1 pp）；3B para 上 `-50` 91.7% vs k=3 75.0%（未校正 p=0.031）。
