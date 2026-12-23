# E1 实跑回报（按说明书 §10 格式）

日期：2026-12-23
数据：`experiments/e1_real_models/runs/*/runs.csv`（6 × 416 行）、`raw/`、`summary/`

```
模型：qwen2.5-8k（Ollama ID 4074e62afc00，base blob sha256-2bada8a7450677000f678be90653b85d364de7db25eb5ea54136ada5f3933730，7.6B Q4_K_M，num_ctx 8192）
      qwen2.5-3b-8k（Ollama ID b0b68f400531，base blob sha256-5ee4f07cdb9beadbbb293e85803c569b01bd37ed059d2715faa7bb405f31caa6，3.1B Q4_K_M，num_ctx 8192）
      API 第三模型：未做（无 key）
任务：taskbank_e1_adapted.json，104 条（dev 30 = 内置英文 30；test 74 = hard 32 + para 12 + zh 30）
      ※ 说明书假设的 tasks/taskbank_v1.json 不在本机（论文工作包缺失），此为如实适配，不是原 taskbank
seeds：1, 2, 3（传给 Ollama seed，逐行记录）
跑了哪些条件：--modes budget --nets wifi --utils 0.55,0.85 --ks -50,3
      （4 条件/任务 = 2 util × 2 top_k；temperature 0；--tool-mode auto）
总运行数：2,496（2 模型 × 104 任务 × 3 seeds × 4 条件；error 非空 0 条）

主要结果（成功率 + Wilson 95% CI，3 seeds 合并；Holm 校正 8 个主比较后全部不显著）：
  7B  dev  u=0.55: -50 0.967 [0.907,0.989]  k=3 0.933 [0.862,0.969]  diff +0.033  McNemar p=0.250  Holm=1.000
  7B  dev  u=0.85: -50 0.967 [0.907,0.989]  k=3 0.933 [0.862,0.969]  diff +0.033  McNemar p=0.250  Holm=1.000
  7B  test u=0.55: -50 0.599 [0.533,0.661]  k=3 0.613 [0.547,0.674]  diff -0.013  McNemar p=0.508  Holm=1.000
  7B  test u=0.85: -50 0.608 [0.543,0.670]  k=3 0.626 [0.561,0.687]  diff -0.018  McNemar p=0.344  Holm=1.000
  3B  dev  u=0.55: -50 1.000 [0.959,1.000]  k=3 1.000 [0.959,1.000]  diff  0.000  McNemar p=1.000  Holm=1.000
  3B  dev  u=0.85: -50 1.000 [0.959,1.000]  k=3 1.000 [0.959,1.000]  diff  0.000  McNemar p=1.000  Holm=1.000
  3B  test u=0.55: -50 0.649 [0.584,0.708]  k=3 0.622 [0.556,0.683]  diff +0.027  McNemar p=0.146  Holm=1.000
  3B  test u=0.85: -50 0.662 [0.598,0.721]  k=3 0.622 [0.556,0.683]  diff +0.041  McNemar p=0.035  Holm=0.281
  （n = 90 for dev, 222 for test；配对 bootstrap CI 见 summary/mcnemar_pooled.csv）

按任务集（次要、未校正，详见 summary/mcnemar.csv 与 descriptive.csv）：
  en   (dev): 7B -50 0.967 / k3 0.933；3B 均 1.000
  hard (test): 7B -50 0.135–0.156 / k3 0.167–0.198；3B -50 0.271–0.281 / k3 0.250
  para (test): 7B 均 0.833；3B -50 0.917 / k3 0.750（p=0.031，未校正）
  zh   (test): 7B 均 1.000；3B -50 0.944–0.967 / k3 0.967
  gold 入选率在 hard 上 -50 为 0.375、k=3 为 0.469；其余集合 ≥0.703。

没做完的 / 缺口：
  - 第三模型 API（无 key）
  - E2 多轮消息表示、E3 检索器泛化、E4 tokenizer 重标定、E5 公开 benchmark：未做
  - 论文工作包缺失：taskbank_v1.json / tools/analyze_stats.py / tools/semantic_check.py 不在本机；
    任务库为现有四套集合拼成的 104 条适配版；统计脚本为 experiments/e1_real_models/analyze_stats.py；
    回归检查改用 python tools/reproduce.py --check（全绿）+ Cangjie 单测
  - 未改动调度逻辑、旧 results_*、MANIFEST.json

意外发现（可选）：
  - 7B 在 hard 集上有 20–24/96 次 "no tool call"（模型直接不调用工具），3B 为 12/96；
    其余失败几乎全是 "wrong tool"，没有缺参数或请求失败。
  - 3B 在中文集（94–97%）明显高于 7B 在 hard 英文集（13–20%），任务集难度差异远大于模型规模差异。
```

## 文件索引

- `plan.md` / `analysis_plan.md`：运行前预注册
- `configs/e1_conditions.json`、`model_digests.md`、`prompts/`
- `runs/qwen7b_seed{1,2,3}/runs.csv`、`runs/qwen3b_seed{1,2,3}/runs.csv`
- `raw/<tag>_seed<k>/*.json`：全量逐次转录（2,496 个，约 16 MB，本地保留、不进 git）
- `raw_failures.zip`：全部 684 个失败样本的转录；`raw_samples/`：16 个成功抽样
- `summary/README.md`、`summary/*.csv`
