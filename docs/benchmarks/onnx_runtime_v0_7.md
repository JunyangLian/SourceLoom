# mDeBERTa ONNX fp32 部署检查（Phase B）

- 模型：`MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`（MIT，ONNX fp32）
- 离线：`HF_HUB_OFFLINE=1`、`local_files_only=True`，未访问网络；

| 指标 | 数值 |
| --- | ---: |
| 模型体积 | 1116 MB |
| 冷启动总耗时（进程启动→首次推理） | 10278.1 ms |
| 其中依赖导入 | 6419.2 ms |
| 其中 tokenizer + 会话加载 | 3792.0 ms |
| 首次推理 | 49.5 ms |
| 热推理 P50 / P95 | 44.8 / 50.4 ms |
| RSS | 1669.1 MB |

## 分发文件检查

- 快照文件：added_tokens.json, config.json, model.safetensors, special_tokens_map.json, spm.model, tokenizer.json, tokenizer_config.json
- 许可证文件：缺失
- 若随安装包分发，必须补 `LICENSE` 与模型来源说明，不能只拷贝 ONNX 权重。

## 说明

- 冷启动包含 Python 解释器之后的所有步骤，但不含安装包解压/杀毒扫描；
- RSS 为当前进程值，不是峰值；INT8 已判负，本检查只覆盖 fp32；
- 结果用于判断能否离线分发，不代表证据核验质量。
