# artifact —— 复现说明

> 目标：别人拿到这个包，能一条命令校验数据、重跑实验、重画图、重出覆盖率。

## 环境

| 组件 | 版本 / 说明 |
|---|---|
| Python | 3.13（>=3.10 应可） |
| matplotlib | 3.11.0 |
| numpy | 2.4.3 |
| Cangjie | **1.0.5 LTS**（`cjpm 1.0.5`） |
| 平台 | Windows x86_64（开发机：MateBook，Cangjie 装在 `D:\develop\Cangjie`） |

```powershell
pip install -r artifact\requirements.txt
```

> `tokenizers` 不列在 requirements 里（缺 tokenizer.json，见
> `experiments/tokenizer/recalibration.md`）。需要时 `pip install tokenizers`。

## Cangjie 工具链（当前包内没有）

- 包内只有 `projects/agentbudget4cj/` 的**源码**（11 个 `.cj` + `cjpm.toml`），
  **没有** `cjc` / `cjpm` 二进制，也没有容器镜像。
- 需要从 Cangjie 官方安装 1.0.5 LTS（`CANGJIE_HOME` 指向安装目录，把 `bin` 加进 PATH）。
- **路径不能含中文**：`cjpm` 的 `--scan-dependency` 在非 ASCII 路径上会报
  `Invalid unicode scalar value`。本包的目录名「论文工作包」是中文 ——
  **要跑 Cangjie 请把 `projects/agentbudget4cj/` 复制到一个纯 ASCII 路径**（例如 `C:\tmp\ab4cj`）。

## 命令

```powershell
# 1) 校验声明与磁盘数据是否一致（不需要 Cangjie，也不需要模型）
python tools\reproduce.py --check

# 2) 重画论文图（中文版 → paper/figures/；注意保存位置，见下）
python tools\make_figures.py

# 3) 画英文版图 → figures_en/
python tools\make_figures_en.py

# 4) 论文交叉引用 / 图表引用自检
python tools\check_paper.py

# 5) 一致性自检（论文/数据/图/引用/任务集）
python tools\semantic_check.py

# 6) 配对统计（Wilson CI / McNemar / bootstrap / Holm）
python tools\analyze_stats.py --suite results_score_k --group top_k

# 7) 重新导出任务集（tasks/）
python tools\make_tasks.py

# 8) 重测覆盖率（需要 Cangjie + ASCII 路径）
powershell -ExecutionPolicy Bypass -File tools\cj.ps1 -Project agentbudget4cj cover
```

> `make_figures.py` 默认写到 `paper/figures/`（本包内）。重跑后如需刷新
> `figures_v2/` 和 `figures_en/`，复制或重跑覆盖即可。

## 数据位置

| 内容 | 路径 |
|---|---|
| 实验原始数据（26 套件） | `experiments/results*/runs.csv` |
| 套件声明 / 校验 | `experiments/MANIFEST.json`、`tools/reproduce.py` |
| 冻结检索语料 | `eval-corpus/`（`MANIFEST.json` 有 SHA256） |
| 任务集 | `tasks/taskbank_v1.json`（100 条）+ `hard_set_v1.json` + `zh_set_v1.json` |
| 覆盖率报告（2026-12-17 重测） | `coverage/`（`coverage.json` + HTML） |

## 重测的覆盖率（2026-12-17）

| 口径 | 行覆盖 | 分支覆盖 |
|---|---|---|
| **库代码**（排除 bench/main/测试文件） | **89.4%**（608/680） | **67.7%**（425/628） |
| 全文件 | 84.3%（1611/1912） | 56.9%（650/1142） |

> 旧的 88.6%/66.8% 是 2026-09-24 对 8 文件版本测的，已作废。

## 许可

- 代码：**Apache-2.0**（`LICENSE`）
- 数据：**CC-BY-4.0**（`DATA_LICENSE`）

## 已知缺口

- 真实模型主实验（3 模型 × 100 任务 × 3 seeds）**未做** —— 见 `实跑实验说明.md`。
- 真实 tokenizer 重标定**未做**（缺 tokenizer.json）。
- 公开 benchmark 子集**未做**。
- 图 10 / 图 11（SVG）在 `deliverables/仓颉项目1.5/图表/`，未在 `figures_v2`/`figures_en` 里重新生成。
