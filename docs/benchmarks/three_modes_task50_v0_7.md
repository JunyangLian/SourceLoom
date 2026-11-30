# 三模式对照（v0.7 Task 50）

- 语料：自建受控小文本 8 篇（无用户资料）
- Standalone：确定性程序；Local：本机 Ollama；External：已配置且允许云端的外部 API
- Local：untested · qwen2.5-coder:3b-local · probe_TimeoutError · 探测 45,014 ms
  （本轮单独跳过本地探测，避免与 QLoRA 训练和积压请求互相拖死）
- External：untested  · probe_http_429 · 探测 516.0 ms

## 各任务 F1

| 任务 | Standalone | Local | External | 推荐策略 |
| --- | ---: | ---: | ---: | --- |
| document_classification | — | untested | untested | insufficient_evidence |
| topic_tags | — | untested | untested | insufficient_evidence |
| numeric_fact | 1.00 | untested | untested | deterministic_preferred |
| qualifier_detection | — | untested | untested | insufficient_evidence |
| method_extraction | — | untested | untested | insufficient_evidence |
| relation_discovery | — | untested | untested | insufficient_evidence |
| deduplication | 1.00 | untested | untested | deterministic_preferred |
| conflict_analysis | 1.00 | untested | untested | deterministic_preferred |
| knowledge_page | 1.00 | untested | untested | deterministic_preferred |
| query_constraint | 1.00 | untested | untested | deterministic_preferred |

## 环境与阻塞

- Local：Ollama 已安装 `qwen2.5-coder:3b-local`，但本机 GPU 正被 QLoRA 训练占用，
  45 s 探测未返回；空闲时单次 28 Token 调用实测约 107 s，仍未达到可批量评测的速度。
  因此 Local 全量任务标记 untested，而不是用 Mock 结果冒充真实分数。
- External：配置的智谱 `glm-5.3-flashx` 探测返回 HTTP 429（限流或额度），
  未执行任务；本条只记录状态码，不记录密钥与请求头。
- 配置不一致：应用设置里 `provider=ollama` 但 `base_url` 指向云端；
  本评测按云端 OpenAI 协议覆盖 provider 后才完成探测，设置页需要修正（Task 57）。

## Mock 验证

- `core/tests/test_three_mode_eval.py` 用 Mock 响应验证了调用、JSON 解析、
  集合 F1、Token 统计与策略判定的完整链路；Mock 分数不代表模型质量。

复跑：

```powershell
cd core
python -m benchmarks.three_mode_eval --db <应用库> \
  --json D:/ShiyuanData/evals/baseline_v0_7/three_modes_task50.json \
  --report docs/benchmarks/three_modes_task50_v0_7.md
```

## 说明

- 分数是受控小语料的集合 F1，不代表用户真实语料的模型质量；
- 每次模式只跑 1 次，未做多次采样与置信区间；
- 模型输出只作为候选对照，不写回正式知识库；
- 知识页引用率（Standalone）：1.0；
- 没有可用模型时标记 untested，不能用 Mock 结果替代。
