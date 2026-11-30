# 内嵌 Provider 打包推理基准（Phase D）

- 包目录：`D:\ShiyuanData\models\embedded`；质量状态：`experimental`；
- 生产可用：False（门禁仍拒绝该包）；
- 冷加载：11956.0 ms；首次推理：92.9 ms；
- 热推理 P50/P95：92.9 / 105.9 ms；

| 集合 | Accuracy | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: |
| 独立 44（Provider） | 0.9091 | 0.9048 | 0.9048 | 0.9048 |
| 独立 44（ONNX 基线） | 0.9091 | 0.9048 | 0.9048 | 0.9048 |

- 与 ONNX 基线逐条一致率：**1.0**；
- 包内文件：added_tokens.json, config.json, manifest.json, model.onnx, special_tokens_map.json, spm.model, tokenizer.json, tokenizer_config.json；

## 说明

- 本基准直接实例化 Verifier，绕过生产门禁，只为验证离线加载路径；
- 包仍是 experimental，`load_verifier()` 返回 None，生产不可用；
- 质量结论不变：真实语料 Precision 未达 95%。
