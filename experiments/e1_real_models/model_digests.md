# 模型版本与 digest

记录日期：2026-12-23（运行前采集）

| 名称 | Ollama ID | 基础 blob sha256 | 参数量 | 量化 | num_ctx | 模板 |
|---|---|---|---|---|---|---|
| `qwen2.5-8k` | `4074e62afc00` | `2bada8a7450677000f678be90653b85d364de7db25eb5ea54136ada5f3933730` | 7.6B | Q4_K_M | 8192 | Qwen chatml（ollama show --modelfile） |
| `qwen2.5-3b-8k` | `b0b68f400531` | `5ee4f07cdb9beadbbb293e85803c569b01bd37ed059d2715faa7bb405f31caa6` | 3.1B | Q4_K_M | 8192 | Qwen chatml（ollama show --modelfile） |
| API 第三模型 | N/A | N/A | — | — | — | 未做（无 key，留槽位） |

采集命令：

```powershell
ollama list
ollama show qwen2.5-8k --modelfile
ollama show qwen2.5-3b-8k --modelfile
ollama show qwen2.5-8k
ollama show qwen2.5-3b-8k
```

两个 8k 变体均由 `qwen2.5:7b-instruct` / `qwen2.5:3b-instruct` 加
`PARAMETER num_ctx 8192` 创建，`temperature=0` 由 harness 每次请求显式传入。
