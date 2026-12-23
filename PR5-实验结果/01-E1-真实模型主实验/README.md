# E1 真实模型主实验（本机执行版）

依据 `D:\桌面\实跑实验说明.md`（2026-12-17）。预注册文档见 `plan.md` 与
`analysis_plan.md`（运行前写）。

## 目录

| 路径 | 内容 |
|---|---|
| `plan.md` | 设计、偏差、停止规则 |
| `analysis_plan.md` | 预注册分析计划 |
| `tasks/taskbank_e1_adapted.json` | 104 条任务（dev 30 + test 74），由内置 en/hard/para/zh 拼成 |
| `configs/e1_conditions.json` | 模型、seeds、条件、计划运行数 |
| `prompts/` | system / user / tool / JSON 回退提示词原文（v1） |
| `model_digests.md` | Ollama 模型 digest 与参数 |
| `runs/<tag>_seed<k>/runs.csv` | 逐次运行记录（含 `seed`/`split`/`taskset`） |
| `raw/<tag>_seed<k>/*.json` | 全量逐次转录（2,496 个，约 16 MB）；**本地保留，不进 git**（见 `.gitignore`） |
| `raw_failures.zip` | 全部失败样本的转录（684 个，约 1.1 MB，进 git） |
| `raw_samples/` | 成功样本抽样（16 个：模型 × taskset × top_k 各 1 条，util 0.55） |
| `summary/` | `analyze_stats.py` 生成的表（CSV + README.md） |
| `analyze_stats.py` | Wilson CI / McNemar / bootstrap / Cohen's h / Holm |
| `REPORT.md` | 完成后回报（按说明书 §10 格式） |

## 与说明书的差异

- `论文工作包/`（`tasks/taskbank_v1.json`、`tools/analyze_stats.py`、
  `tools/semantic_check.py` 等）在本机不存在；任务库由现有四套任务集拼成，
  统计脚本自写，回归检查用 `tools/reproduce.py --check` + Cangjie 单测。
- 第三模型 API 未做；E2–E5 未做。

## 复现

```bash
PY=/d/Anaconda3/python.exe
E=http://127.0.0.1:11434/v1
TS=experiments/e1_real_models/tasks/taskbank_e1_adapted.json
$PY experiments/experiment.py --out experiments/e1_real_models/runs/qwen7b_seed1 \
  --edge-url $E --cloud-url $E --model qwen2.5-8k \
  --taskset $TS --seed 1 --tool-mode auto \
  --modes budget --nets wifi --utils 0.55,0.85 --ks -50,3 \
  --raw-dir experiments/e1_real_models/raw/qwen7b_seed1
$PY experiments/e1_real_models/analyze_stats.py
```
