# 任务集（task bank）

> 版本 v1 ｜ 生成日期 2026-12-17 ｜ 来源：`tools/make_tasks.py`

## 文件

| 文件 | 条数 | 说明 |
|---|---|---|
| `taskbank_v1.json` | **100** | 全量任务集（dev 30 + test 70） |
| `hard_set_v1.json` | 32 | 困难任务（`kind`: nosig 12 / weak 10 / ambig 10） |
| `zh_set_v1.json` | 30 | 中文任务（与英文基础集共用 5 个金标工具） |

## 字段

| 字段 | 含义 |
|---|---|
| `id` | 任务 ID，形如 `calendar.create#0` / `...\#zh0` / `...\#nosig0` / `...\#new0` |
| `utterance` | 用户原话 |
| `gold_tool` | 金标工具 |
| `required_args` | 该工具调用的必填参数名（为空表示无参数工具） |
| `difficulty` | 难度：0.2 (easy) / 0.5 (medium) / 0.8 (hard) |
| `lang` | `en` / `zh` |
| `split` | `dev` / `test`（划法见下） |
| `source` | `self-authored` |
| `annotator` | 标注人 |
| `kind` | 仅 hard 集有：`nosig` / `weak` / `ambig` |

## split 怎么划的（如实说明）

- **dev = 30 条英文基础任务**。它们就是 `docs/14` §8 做 α 阈值扫参时用的同一批查询——**已经被用于调参，不能当 held-out**。
- **test = 30 条中文 + 32 条 hard + 8 条新增 = 70 条**。

> ⚠️ 因此：如果实验要报「严格 held-out」的结果，应当只用 `split == "test"` 的 70 条。
> 如果要按「100 任务」的口径跑（3 模型 × 100 任务 × 3 seeds），那就是 dev+test 全部 100 条，需要在论文里说明 dev 部分曾参与调参。

## 100 条是怎么来的

- 30 英文基础 + 30 中文 + 32 hard：原样来自 `experiments/experiment.py` 的 `TASKS` / `TASKS_ZH` / `TASKS_HARD`，没有改动内容。
- **8 条新增**（id 以 `#new` 结尾），补齐到 100：覆盖原先没有被当作金标的 8 个工具
  （`email.compose` / `map.navigate` / `timer.set` / `alarm.create` / `weather.query` /
  `translate.text` / `clipboard.read` / `battery.status`）。
  措辞按现有英文任务的同一风格写，**由 AI 起草、组长复核**。

## 金标（gold）的定义

对每条任务，`gold_tool` 是能够满足该用户请求的那个工具，`required_args` 是它的必填参数。
`verify()` 判「成功」的判据是：**模型调用了 gold 工具且给出必填参数**，而不是真实世界的任务是否完成
（见论文 §7.7 的构念效度讨论）。

## 难度分层

沿用原始任务集的 difficulty 数值（0.2/0.5/0.8），不是重新标注的。
`hard` 集另有 `kind`：`nosig`（无词法信号）、`weak`（弱金标）、`ambig`（歧义）。

## 已知限制

- **没有 inter-annotator agreement**：全部任务为单人（+AI 起草）构造，**未做两人独立标注**。
  这一项按计划仍未完成（见 `experiments/` 的 e1 计划）。
- 8 条新增任务没有经过词法打分器调参，建议在 e1 中作为 test 使用。
- 任务集**不是公开 benchmark 的子集**；泛化性仍是最主要的效度威胁（论文 §7.2）。

## 复现

```powershell
python tools\make_tasks.py
```
