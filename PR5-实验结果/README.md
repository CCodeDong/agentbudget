# PR #5 实验结果汇总

> PR #5「α 重标定 + E1 真实模型主实验（2,496 次）」 ｜ 作者 Ronne-Ar
> 合并提交 `05d2d18`（2026-12-23 Merge pull request #5）
>
> 本目录是 PR #5 实验结果的**集中副本**。**原始数据仍在 `experiments/` 下**（内容一致）。

## 目录

| 目录 | 内容 | 原位置 |
|---|---|---|
| `01-E1-真实模型主实验/` | E1：2 模型 × 104 任务 × 3 seeds × 4 条件 = **2,496 次** | `experiments/e1_real_models/` |
| `02-alpha重标定/` | α 重标定：10 个决策层 suite + 9 个 e2e suite | `experiments/results_alpha/` |
| `03-语义检索与秩融合/` | 语义检索与 RRF：9 个 suite | `experiments/results_semantic/` |
| `04-文档/` | 22 / 23 / 24 三份实验文档 | `docs/` |

---

## 一、E1 真实模型主实验（`01-E1-真实模型主实验/`）

**设置**：Qwen2.5 7B / 3B（Ollama，num_ctx 8192）· 2 util（0.55 / 0.85）× 2 top-k（−50 / k=3）
× 3 seeds × 104 任务 = **2,496 次**（error 0 条）。

任务集 = `tasks/taskbank_e1_adapted.json`：dev 30 + test 74 = 104
（test = hard 32 + para 12 + zh 30）。**这是适配版任务集，不是原 `taskbank_v1`。**

**主要结果**（3 seeds 合并，Wilson 95% CI）：

| 模型 | split | util | −50 | k=3 | diff | McNemar p | Holm p |
|---|---|---|---|---|---|---|---|
| 3B | dev | 0.55 | 1.000 | 1.000 | 0.000 | 1.000 | 1.000 |
| 3B | dev | 0.85 | 1.000 | 1.000 | 0.000 | 1.000 | 1.000 |
| 3B | test | 0.55 | 0.649 | 0.622 | +0.027 | 0.146 | 1.000 |
| 3B | test | 0.85 | 0.662 | 0.622 | +0.041 | 0.035 | 0.281 |
| 7B | dev | 0.55 | 0.967 | 0.933 | +0.033 | 0.250 | 1.000 |
| 7B | dev | 0.85 | 0.967 | 0.933 | +0.033 | 0.250 | 1.000 |
| 7B | test | 0.55 | 0.599 | 0.613 | −0.013 | 0.508 | 1.000 |
| 7B | test | 0.85 | 0.608 | 0.626 | −0.018 | 0.344 | 1.000 |

**结论：8 个主比较做 Holm 校正后，全部不显著。**

**文件索引**
- `REPORT.md` — 完整实跑回报（先读这个）
- `plan.md` / `analysis_plan.md` — 运行前预注册
- `runs/qwen{7b,3b}_seed{1,2,3}/runs.csv` — 6 × 416 行 = 2,496 次
- `summary/` — `descriptive.csv`、`mcnemar.csv`、`mcnemar_pooled.csv`、`README.md`
- `raw_failures.zip` — 全部 684 个失败样本的转录（1.1 MB；全量 16 MB raw 未进 git）
- `raw_samples/` — 16 个成功抽样
- `tasks/taskbank_e1_adapted.json` — 104 条适配版任务集
- `configs/e1_conditions.json`、`model_digests.md`、`prompts/`、`analyze_stats.py`

**没做完的**：第三模型 API（无 key）；E2 多轮消息表示、E3 检索器泛化、E4 tokenizer 重标定、E5 公开 benchmark — 均未做。

---

## 二、α 重标定（`02-alpha重标定/`）

**结论**：**α=50 已是整数阈值（`ceil(top·α/100)`）的边界；α 一过 50 就跨档 → α=50 不改。**

- `rrf,lowsignal` 把 hard 金标召回从 16/32 拉到 **25/32**（+56%），但 7B 端到端成功仍 **5/32 → 5/32**（零转化）
- 收紧 k 是**零和**：RRF 的增益全落在 weak 类，`lowsignal` 的增益全落在 nosig 类，两者正交
- **结论：瓶颈在模型对候选的选择，不在 k 的数量或召回**
- 默认行为未变：policy 为空 → `rrf` / `semadaptive` 关闭；α 默认 50

**目录**：`decision/` 10 个决策层 suite、`e2e/` 9 个端到端 suite、
`alpha_eval.csv`（主表）、`alpha_eval_per_kind.csv`（nosig/weak/ambig 拆分）、
`alpha_eval_flips.csv`、`e2e_eval*.csv`。

---

## 三、语义检索与秩融合（`03-语义检索与秩融合/`）

- **语义检索**（docs/22）：bge-m3 嵌入相似度混入打分后，hard 召回 **12/32 → 26/32**，
  但端到端成功率 **5/32 → 4/32**（没有提升）
- **秩融合 RRF**（docs/23）：hard 金标召回 **12/32 → 16/32**、para **10/12 → 12/12**，
  7B 单轮成功率**没有变化**（hard 5/32、para 10/12）
- 文件：`semantic_eval.csv`、`rrf_eval.csv` 及各自 3 个 suite 的 runs/summary

---

## 与本次 PR 一起落库的其它内容（不在本目录内）

- 仓颉源码：`projects/agentbudget4cj/src/{tool,scheduler,main}.cj`（语义混合、RRF、`squeezeReserve`）
  + 5 个新测试（Cangjie 测试 **99/99 通过**）
- 脚本：`experiments/experiment.py`（`--taskset` / `--seed` / `--raw-dir`）、
  `experiments/alpha_report.py`、`experiments/embed_tools.py`、`tools/reproduce.py`
- 论文：`deliverables/仓颉项目1.5/论文/01-论文初稿.md` 仅 +4 行（§8 的 α 补做说明）
- 材料包：`deliverables/仓颉项目1.5/关键文档/22,23,24` 与 `实验数据/results_semantic/`

> ⚠️ **E1 的实验结果还没有写进论文**，目前只在 `01-E1-真实模型主实验/REPORT.md`。

---

## 复现 / 校验

```bash
# 45 个已登记套件的网格与磁盘数据一致
python tools/reproduce.py --check

# 重算 α 决策表
python experiments/alpha_report.py \
    --root experiments/results_alpha/decision \
    --out  experiments/results_alpha/alpha_eval.csv

# 重算 E1 统计
python experiments/e1_real_models/analyze_stats.py

# 仓颉测试
powershell -ExecutionPolicy Bypass -File tools/cj.ps1 -Project agentbudget4cj test
```

已实测：`reproduce.py --check` 45 套件全部通过；Cangjie 测试 99/99 PASSED。
