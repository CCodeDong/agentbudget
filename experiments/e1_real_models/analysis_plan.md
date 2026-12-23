# E1 分析计划（预注册，看数据之前写）

日期：2026-12-23

## 主分析（按模型 × util × top_k，dev/test 分开）

1. **成功率 + Wilson 95% CI**（对 3 个 seed 合并，n = 任务数 × 3）。
2. **配对 McNemar**：同一 (model, util, split) 内，`-50` vs `k=3`；
   配对单位 = (task_id, seed)；用精确二项检验（双侧）。
3. **配对 bootstrap 95% CI**：对任务做重采样（保留该任务的所有 seed），
   10,000 次，报告成功率差的置信区间。
4. **Cohen's h**：两个比例的效应量。
5. **Holm 校正**：对主比较族（2 模型 × 2 util × 2 split = 8 个 McNemar）做 Holm。
6. 按 `taskset`（en/hard/para/zh）补充同样的表，作为次要分析（不做多重校正宣称）。

## 错误分类

从 `detail` / `error` / `call_source` 归类：
- `wrong tool`
- `missing args`
- `no tool call`
- `arguments not valid json`
- `request failed`（`error` 非空）

## 解释规则（先定）

- 若 `-50` 与 `k=3` 的差异 CI 跨 0、McNemar p 不显著 → 报告“在本规模下无显著差异”，
  不宣称支配。
- 若 `-50` 显著更好 → 与论文 §6.7 方向一致；若 `k=3` 更好 → 如实报告反例。
- 所有数字由 `analyze_stats.py` 从 `runs/*/runs.csv` 生成，不手抄。
