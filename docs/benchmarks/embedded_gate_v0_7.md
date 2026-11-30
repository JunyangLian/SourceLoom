# 内嵌 Provider 打包与质量门禁（Phase C/D）

- 目录：`D:\ShiyuanData\models\embedded`
- 质量状态：`experimental`；Precision：0.8214；人工 Gold：False
- 安装：False；生产可用：False；
- 门禁原因：`missing_files:LICENSE;quality_status:experimental;precision_below_0.95;no_human_gold`

## 结论

- **门禁拒绝**：该模型不得进入生产链路，调用方必须回退确定性能力。

校验和覆盖 `model.onnx` 与 `tokenizer.json`；许可证缺失会单独阻止生产加载。
