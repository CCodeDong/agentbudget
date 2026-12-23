# Prompt 原文

- `system_budget_sample.txt`：budget 模式下、选中 3 个工具时的 system prompt（v1，由 `build_system_prompt` 生成；每次运行按实际 k 生成）
- `system_eager.txt`：eager 模式 system prompt（v1）
- `prompt_mode_suffix.txt`：auto 模式回退的 JSON 契约后缀（v1）
- `tools_openai_sample.json`：OpenAI `tools` 数组样例（v1，按选中的工具生成）
- `user_task_sample.txt`：user 消息样例（直接用任务 utterance）
- 多轮 planner/executor/verifier 提示词（v1/v2）本轮 E1 单轮未使用，见 `experiments/experiment.py` 的 `run_multiturn`。
