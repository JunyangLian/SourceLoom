# 内嵌专用模型研究与横评（v0.7 Phase A）

> 目的：为「内嵌式知识智能引擎」选择可随 Windows 安装包分发、CPU 可推理的专用模型。
> 本页只记录**已核对**的事实与待验证项；官方宣传成绩不作为选型依据。
> 核对日期：2026-11-30。

## 一、候选模型事实表

| 模型 | 参数 / 编码器 | 语言 | 许可证 | 权重分发 | CPU / ONNX 现状 | 适用任务 |
| --- | --- | --- | --- | --- | --- | --- |
| GLiNER2 `gliner2.5-multi-v1` | 287M / mDeBERTa-v3-base | 多语言 | Apache-2.0 | HuggingFace 公开 | 官方声明 CPU 优先；ONNX 未见官方说明（待验证） | 实体、关系、分类、结构化记录 |
| GLiNER2 `gliner2.5-small-v1` | 74M / DeBERTa-v3-xsmall | 英文 | Apache-2.0 | 公开 | 明确面向边缘 CPU | 英文快速抽取 |
| GLiNER2 `gliner2-multi-v1` | ~205M / mDeBERTa-v3-base | 多语言 | Apache-2.0 | 公开 | 同上 | 多语言 span 抽取 |
| mDeBERTa-v3-base-mnli-xnli | 0.3B / 12 层 768 hidden | 16 语言（XNLI） | MIT | 公开，HF 页面带 ONNX 标记 | 可导出 ONNX；本轮实测 CPU/INT8 | 证据核验、语义蕴含、冲突判断 |
| MiniCheck-Flan-T5-Large | 770M | 英文 | MIT | 公开 | PyTorch 推理；ONNX 待验证 | 句子级事实核验 |
| MiniCheck-RoBERTa/DeBERTa-Large | 0.4B | 英文 | MIT | 公开 | 待验证 | 同上（更快） |
| NuExtract-2.0-2B | 2B / Qwen2-VL | 多语言 | MIT | 公开 | 图像-文本模型，CPU 成本高；ONNX 未见官方说明 | 复杂结构化抽取 |
| PaddleNLP UIE `uie-base` | 12L768H（约 118M） | 中文 | Apache-2.0 | 公开 | Paddle 推理；ONNX 需 Paddle2ONNX（待验证） | 中文实体/关系/事件抽取 |
| UIE `uie-mini / micro / nano` | 6L384H / 4L384H / 4L312H | 中文 | Apache-2.0 | 公开 | CPU 友好（待实测） | 轻量中文抽取 |
| UIE `uie-m-base / m-large` | 12L768H / 24L1024H | 中英 | Apache-2.0 | 公开 | 待验证 | 中英混合抽取 |
| tiny-graph-extractor | Qwen3.5-0.8B + QLoRA/GRPO | 英文为主 | 仓库方法 | 非成品权重 | 训练方法参考，非 ONNX 交付 | 关系抽取训练方法 |
| Qwen3-4B（对照） | 4B | 多语言 | Apache-2.0 | 公开 | CPU 推理慢，权重约 8GB | 通用对照基线 |

事实来源见文末。未列出“官方准确率”作为结论，原因是任务、语料与指标口径不同。

## 二、按任务的选择倾向（待实测确认）

| 任务 | 首选 | 理由 | 需要验证 |
| --- | --- | --- | --- |
| Evidence Verification（P0） | mDeBERTa XNLI / MiniCheck | 专用 NLI 模型小、可离线、中文有 XNLI 训练 | 中文真实语料准确率、误判类型 |
| Query Alignment（P0） | 确定性约束 + NLI 组合 | 查询约束多数可规则化，语义部分用 NLI 判“是否回答问题” | 组合阈值与误拒绝率 |
| Knowledge Extraction | GLiNER2 multi / UIE | schema 驱动，参数 200–300M | 中文数值、单位、限定条件保留 |
| Knowledge Matching | NLI + 规则（家族/数值） | 冲突与重复更多是结构问题 | 条件差异与时间版本 |
| Classification | GLiNER2.5-Decide / 规则 | 多标签分类小模型足够 | 中文标签稳定性 |
| Entity & Relation | GLiNER2 multi / UIE | 都支持零样本 schema | 关系方向与证据绑定 |
| Knowledge Composition（P2） | 外部大模型（可选） | 复杂编排不宜用小模型硬扛 | 成本与收益 |

## 三、部署约束（Phase B）

- 目标：ONNX Runtime CPU + INT8；权重作为独立资源文件，不嵌入核心 EXE；
- 目标体积：总参数约 300M、权重约 300MB、安装包 ≤ 600MB；
- 8GB RAM 可运行、16GB 推荐、无独显、无网络可用；
- 生产环境不依赖 Ollama、CUDA 或完整 PyTorch；
- 可关闭、可替换、可独立升级；模型不可用时回退确定性能力。

### ONNX fp32 离线部署检查（Phase B）

| 指标 | 实测 |
| --- | ---: |
| 模型体积 | 1,116 MB |
| 冷启动（进程启动→首次推理） | 10.3 s（依赖导入 6.4 s + 加载 3.8 s） |
| 首次推理 | 49.5 ms |
| 热推理 P50 / P95 | 44.8 / 50.4 ms |
| RSS | 1,669 MB |
| 离线加载 | 通过（`HF_HUB_OFFLINE=1` + `local_files_only`） |
| 许可证文件 | **缺失**（缓存快照只有 config/tokenizer/权重） |

结论：技术上可以离线分发，但代价是 1.1 GB 安装体积和约 1.7 GB 内存，
8 GB 内存机器只能作为可选组件懒加载。分发时必须补 `LICENSE` 与来源说明，
不能只拷贝 ONNX 权重。该检查只证明“能运行”，不改变零样本质量不达标的事实。

## 四、风险与待验证项

1. **中文证据核验质量未知**：mDeBERTa 的 XNLI 性能是非英语平均 ≈80% 量级，
   不能假定中文达到英文水平；必须在本项目语料上实测。
2. **模型置信度不是事实依据**：NLI 输出只作为候选过滤与排序信号，
   仍要通过证据、权限、版本、限定条件与生命周期校验。
3. **许可证与分发**：GLiNER2 / UIE / mDeBERTa / MiniCheck / NuExtract 均允许商用，
   但需在发行包中保留许可证与来源说明；Bespoke-MiniCheck-7B 需商业授权，暂不采用。
4. **ONNX 一致性**：DeBERTa 系列导出可行，但量化后阈值可能需要校准；
   本轮用 INT8 与 fp32 的逐条一致率判断。
5. **训练数据合规**：不得使用用户私人文件训练；训练集只用公开数据、
   合成样本与明确授权语料。

## 五、本轮实际执行

- 已实现 [`core/benchmarks/embedded_models_eval.py`](../../core/benchmarks/embedded_models_eval.py)：
  24 条受控中英证据对，比较确定性基线、mDeBERTa NLI、ONNX fp32 与 INT8；
- 结果与失败类别：[`docs/benchmarks/embedded_models_v0_7.md`](../benchmarks/embedded_models_v0_7.md)；
- 已完成 GLiNER2 与 UIE 的实际推理；MiniCheck、NuExtract 仍标记 untested，
  不以文档能力替代实测。

## 六、本轮实测结论（2026-11-30，24 条中英证据对）

| 方案 | Accuracy | F1 | P50 | 说明 |
| --- | ---: | ---: | ---: | --- |
| 逐字规则基线 | 0.625 | 0.667 | — | 召回 1.0、精度 0.5，凡“数字与主体都在原文”即判支持 |
| mDeBERTa XNLI（PyTorch） | 0.8333 | 0.8182 | 199.3 ms | 仍需 CPU 4 线程，机器同时跑 QLoRA |
| 确定性 + mDeBERTa（先拒后判） | **0.875** | **0.8571** | — | 误支持从 6 降到 3，召回仍为 1.0 |
| mDeBERTa ONNX fp32 | 0.8333 | 0.8182 | 56.7 ms | 与 PyTorch 同分，约 3.5× 加速，体积 1.1 GB |
| mDeBERTa ONNX 动态 INT8 | 0.375 | 0.5455 | 38.9 ms | **负结果**：全部预测为支持，与 fp32 一致率 0.54 |
| mDeBERTa ONNX 静态 INT8（QDQ，200 条校准） | 0.375 | 0.5455 | 178.3 ms | **负结果**：概率塌缩到 0.67–0.78，最优阈值 F1 仅 0.429；体积 281 MB |

组合策略在受控集上把误支持从 6 降到 3，剩余错误集中在
`ambiguous_time`（缺年份的概括陈述）、`wrong_unit` 与一个 `wrong_value`；
也就是说，规则 + NLI 能补一部分语义错误，但“省略限定/单位”这类
信息缺失仍无法靠零样本 NLI 可靠识别。

### 语义型诊断集（17 条，后补，非独立测试集）

| 方案 | Accuracy | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: |
| 逐字规则 | 0.6471 | 0.5455 | 0.8571 | 0.6667 |
| mDeBERTa ONNX fp32 | 0.5882 | 0.5 | 0.7143 | 0.5882 |
| 确定性 + NLI | 0.6471 | 0.5714 | 0.5714 | 0.5714 |

零样本 NLI 的主要失败：

- **高置信误支持**（应拒却给 0.83–0.997）：跨句拼接（“采集 70 个，质控后全部保留”）、
  过度概括（“全部通过质控”“每年都是 11 个指标”）、限定条件错配
  （“70 个质控后样本”）、阶段倒置（“质控前保留 65 个”）；
- **误拒支持型陈述**：`雄性样本比雌性样本多`（0.456）、
  `2017 至 2018 年指标数逐年增加`（0.006）；
- 组合策略在语义集上召回降到 0.571，说明它也不是安全的兜底。

这组数据说明：零样本 mDeBERTa 不能作为生产门禁，也不适合做“先拒后判”
的兜底；该诊断集是后补的，只能用于定向失败分析，不能当作泛化准确率。

### 真实语料复测（137 条 Gold Atom，测试集 53 对，按文档家族隔离）

| 方案 | Accuracy | Precision | Recall | F1 | 说明 |
| --- | ---: | ---: | ---: | ---: | --- |
| 逐字规则 | 0.8491 | 0.7419 | 1.0 | 0.8519 | 8 个负例被误判为支持 |
| mDeBERTa ONNX | 0.8868 | 0.7931 | 1.0 | 0.8846 | P50 152 ms；6 个负例误支持 |
| 确定性 + NLI 组合 | 1.0 | 1.0 | 1.0 | 1.0 | **构造偏差，不能当作可用性证据** |

**构造审计（重要）**：137 条正例中 121 条与引文完全相同、16 条互为子串，
测试集独立陈述正例为 **0**。因此上表 recall=1.0、F1≈0.85 只说明模型能识别
“同一段文字”，**不能证明它能核验独立陈述**。有效信号只有负例拒绝能力：
逐字规则 22/30、mDeBERTa 24/30、确定性+NLI 30/30（仍受负例类型构造限制）。

阈值敏感性：0.7 → P 0.895 / R 0.739；0.8 → P 0.917 / R 0.478；
0.9 → P 1.0 / R 0.304。**没有单一阈值能同时达到 95% 精度与可接受召回。**

负例由数值/年份改写生成，恰好是逐字规则能识别的类型，所以组合策略 1.0 是
评测构造造成的循环优势；真实语义型错误（限定条件、跨句、同义改写、
计划与实际混淆）尚未覆盖。

### GLiNER2 中文实测（gliner2.5-multi-v1，287M，CPU）

| 任务 | 结果 | 说明 |
| --- | --- | --- |
| 文档分类（8 篇、5 类） | **Accuracy 1.0**，P50 186 ms | 唯一在当前语料上直接可用的能力 |
| 实体抽取（5 类） | 严格 span F1 0.25；span 包含近似 F1 0.50 | 年份 span 过宽（含动词），样本 span 带数值；“实验/项目”未召回 |
| 关系抽取（uses） | F1 0.0（返回空） | 中文零样本关系未触发，官方示例以英文为主 |

结论：GLiNER2 可以承担**分类**类任务；中文实体/关系零样本抽取不足，
需要中文专用模型（UIE）或微调后才可能用于知识抽取。该结论只基于 1 段文本，
“未命中”不是统计意义上的能力上限。

### UIE 中文实测（uie-base，约 118M，CPU，PaddlePaddle 2.6.2）

| 任务 | 结果 | 说明 |
| --- | --- | --- |
| 实体（严格 span） | P 0.5 / R 0.4 / F1 0.444，单次 3932 ms | 命中 `2017年`、`GATK`；`70个`、`A` 因 span 不含中心词未命中 |
| 实体（包含近似） | P 0.75 / R 0.6 / F1 0.667 | span 边界仍不一致，但覆盖关系成立 |
| 关系（使用） | 命中 0/1 | `[{"研究": ["使用"]}]` 与 `[{"实验": ["使用"]}]` 两版 schema 均未触发 |

对比 GLiNER2（同一文本、同一 gold）：UIE 实体近似 F1 0.667 高于 0.50，
但单次推理 3.9 s（约慢 10 倍），且需要 PaddlePaddle 2.6.2 + PaddleNLP
（本轮因 Paddle 3.3.1 的 PIR 静态图与 Taskflow 不兼容而降级），
权重缓存约 0.9 GB。关系抽取同样为零样本失败，需按领域改写 schema 或微调。
部署结论：UIE 暂不作为内嵌模型候选，除非后续微调能把实体/关系质量与延迟
同时拉到可接受区间。

结论：

- 零样本 mDeBERTa 不足以保证“证据核验 Precision 95%”，不能直接做生产门禁；
- mDeBERTa 相对逐字基线只小幅减少误支持（24/30 vs 22/30 负例被拒），
  且正例构造是复制型，不能据此证明核验独立陈述的能力；
- ONNX fp32 是可行的分发形态；**动态 INT8 与静态 INT8（QDQ + 200 条开发校准）
  都出现概率塌缩**（全部判为支持，最优阈值 F1 ≤0.43），不可部署；
  在找到可用量化方案前保留 fp32（1.1 GB），或改用更小的专用核验模型；
- GLiNER2 与 UIE 已实际推理：分类可用，实体/关系零样本均未达到可集成门槛，
  UIE 延迟与 Paddle 依赖进一步降低其优先级；
- 下一步应构造独立撰写的语义型 claim 集（当前 17 条诊断集是后补的），
  再决定是否启动 SourceLoom-KM 微调；MiniCheck 因英文专用暂不实测；
- 在质量与资源未达标前，不把任何模型接入生产链路。

### 独立撰写 claim 集（44 条，预注册）

| 方案 | Accuracy | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: |
| 逐字规则 | 0.6591 | 0.5938 | 0.9048 | 0.717 |
| mDeBERTa ONNX fp32 | 0.7273 | 0.6957 | 0.7619 | 0.7273 |
| 确定性 + NLI | 0.7727 | 0.7619 | 0.7619 | 0.7619 |

- 预注册：文档与陈述先提交（commit `ca0f0d5`）再跑模型，报告记录 SHA256；
  单次评测，未按结果改题；
- 零样本 NLI 精度 0.6957，**远低于 95% 目标**：7 个负例被高置信支持
  （“完成中修”0.998、“更换叶轮”0.911、“对照组缓解率更高”0.965、
  “试验组 240 例”0.999、“剩余预算 300 万元”0.635 等），
  同时误拒 5 个正例（“B 品种亩产 580 公斤”0.001、“高 40 公斤”0.007）；
- 组合策略只把误支持从 7 降到 5，召回仍 0.762，也不是安全门禁；
- 本集仍是 AI 撰写、非人工 Gold，且只有 44 条；只能用于决策方向，
  不能对外宣称人工质量。

决策：零样本现成模型无法达到“证据核验 95% 精度”；微调在原理上有必要，
但 44 条独立数据不足以启动训练，先扩充独立 claim 集并做人工/独立复核。
在此之前，确定性规则仍是唯一可用门禁（高召回、低精度，必须人工复核）。

### 合成训练数据与零样本诊断（Phase C）

生成器 [`synthetic_claims.py`](../../core/benchmarks/synthetic_claims.py) 只使用模板与随机数，
不读取用户文件；按文档切分 train 840 / dev 240 / test 120，`premise_overlap` 为空，
清单含 SHA256 与类别计数，可用 `--check` 复核。

零样本在 test 120 条上的诊断：

| 方案 | Accuracy | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: |
| 逐字规则 | 0.5833 | 0.5 | 0.8 | 0.6154 |
| mDeBERTa ONNX fp32 | 0.775 | 0.6716 | 0.9 | 0.7692 |
| 确定性 + NLI | 0.75 | 0.6667 | 0.8 | 0.7273 |

类别级系统性失败：

- `plan_vs_actual`：10/10 被误支持（“已经在 X 年完成”“已全部用于设备采购”）；
- `entity_swap`：5/5 误支持（“叶轮”替换“轴承”）；
- `wrong_action`：5/5 误支持（“中修”替换“大修”）；
- `supported_arithmetic`：5/10 被误拒（差值与百分比推理）；
- 比较反转、否定反转、错时间、错单位、跨句拼接为 0 错误。

结论：合成模板能暴露系统性弱点，但语言重复度高，分数不能外推到真实语料；
这批数据只能作为训练增强，不能作为评测集。微调仍暂缓：缺少人工/独立复核，
且当前 4 GB GPU 被 GRPO 训练占用（约 3.5 GB），没有训练资源。

### LoRA 探针：合成数据微调是否值得继续

在 CPU 上用合成 train 训练 LoRA（query/value，r=8，100 步，297,219 可训练参数，
180.9 s），再评估同一适配器：

| 集合 | 基线 Accuracy | 微调 Accuracy | 基线 Precision | 微调 Precision |
| --- | ---: | ---: | ---: | ---: |
| 合成 test（120，同模板不同文档） | 0.775 | **0.95** | 0.6716 | **0.9783** |
| 独立 44（全部） | 0.7727 | 0.9091 | 0.6897 | 0.9048 |
| 独立 44 · 句式与训练重合（32） | 0.7812 | 0.9375 | 0.6957 | 0.9375 |
| 独立 44 · 未重合（12） | 0.75 | 0.8333 | 0.6667 | 0.8 |
| 真实语料 test（53，负例看误支持） | 0.8868 | 0.9057 | 0.7931 | 0.8214（FP 6→5） |
| 受控 24 | 0.7917 | 0.8333 | 0.6429 | 0.6923 |
| 语义 17 | 0.6471 | 0.7647 | 0.5385 | 0.6667 |

解读：

- 同模板集合（合成 test、重合 32 条）大幅提升，说明模型确实学会了模板，
  **不能当作真实泛化**；
- 未重合 12 条 +8.3 个百分点、真实 53 对只多拒 1 个负例（FP 6→5），
  说明有少量迁移，但真实 Precision 仍只有 0.82，远低于 95%；
- 方向可行，但 100 步合成数据不足以支撑正式训练；继续需要：
  公开/授权的中文语义数据、人工复核、新的独立留出集，以及合并后的 ONNX 导出验证；
- 真实语料只能用于评测，**不得用于训练**（用户文件训练禁令）。

复核队列已生成：`D:/ShiyuanData/evals/review_v0_7/claims_review.csv`
（独立 44 条 + 合成抽样 40 条，共 84 条；当前完成 0 条），
`python -m benchmarks.review_queue --check/--merge` 可校验完成度并合并为 JSONL。
复核完成前不得训练，也不得宣称人工质量。

结论：不启动 SourceLoom-KM 正式训练，也不接入生产；保留这条 LoRA 探针线，
等数据与复核补齐后再评估。

### LoRA 合并导出 ONNX

把适配器 `merge_and_unload()` 后导出 ONNX（12.4 s，1,116 MB），
PyTorch 与 ONNX 在三个集合上的预测**一致率均为 1.0**：

| 集合 | Accuracy | Precision | Recall | ONNX P50 |
| --- | ---: | ---: | ---: | ---: |
| 独立 44 | 0.9091 | 0.9048 | 0.9048 | 97.7 ms |
| 合成 test 120 | 0.95 | 0.9783 | 0.9 | 98.9 ms |
| 真实 test 53 | 0.9057 | 0.8214 | 1.0 | 157.0 ms |

说明：

- 微调产物可以合并、导出，部署链路成立；延迟在 CPU 与 GRPO 并行时约 100–157 ms/对；
- 真实 Precision 仍只有 0.8214（误支持 5/53），低于 95% 门槛，不能接入生产；
- 体积仍约 1.1 GB，INT8 已判负，分发体积问题未解决。

### 内嵌 Provider 质量门禁（Phase D 前置）

新增 [`core/shiyuan/embedded.py`](../../core/shiyuan/embedded.py)，并接入
`/api/intelligence` 的 `embedded` 字段。生产加载必须同时满足：

- `quality_status=production`；
- `precision ≥ 0.95`；
- `human_gold=true`；
- 目录含 `model.onnx`、tokenizer、`config.json`、`LICENSE`；
- `manifest.sha256` 与文件一致。

用当前 LoRA 探针模型打包实测（`package_embedded.py`，硬链避免重复占用）：

```
installed=false
production_ready=false
reason=missing_files:LICENSE;quality_status:experimental;precision_below_0.95;no_human_gold
```

打包后的推理路径也用 `embedded.Verifier` 直接测过（绕过门禁，只验证加载）：

| 指标 | 实测 |
| --- | ---: |
| 离线冷加载（tokenizer + ONNX） | 11,956 ms |
| 首次推理 / 热推理 P50 / P95 | 92.9 / 92.9 / 105.9 ms |
| 独立 44 条与合并 ONNX 基线一致率 | **1.0** |
| 包内文件 | tokenizer、config、spm、model.onnx、manifest，缺 LICENSE |

结论：分发与加载链路已实现，但门禁按证据拒绝该模型；`load_verifier()` 返回 None，
调用方回退确定性能力。要进入生产，必须补齐许可证、完成人工复核、达到 95% 精度，
并重新生成 manifest。

### 未跑模型的取舍（明确记为 untested）

| 模型 | 决定 | 理由 |
| --- | --- | --- |
| MiniCheck（Flan-T5-Large / DeBERTa-Large） | 不实测、不集成 | 英文句子级核验；当前语料以中文为主，需先翻译，且 770M/0.4B 权重与 CPU 成本高于 mDeBERTa，收益不明确 |
| NuExtract-2.0-2B | 不实测 | 2B 视觉-文本模型，CPU 推理成本高；当前任务用不上图像输入 |
| Qwen3-4B | 不跑 | CPU 不友好、权重约 8GB；只作为通用对照，不进入内嵌候选 |

如果后续目标转为英文知识库，或需要复杂结构化抽取，再补跑 MiniCheck / NuExtract，
并把结果加入同一套评测口径。

## 七、事实来源

- GLiNER2 仓库与模型表：<https://github.com/fastino-ai/GLiNER2>
- mDeBERTa-v3-base-mnli-xnli：<https://huggingface.co/MoritzLaurer/mDeBERTa-v3-base-mnli-xnli>
- MiniCheck 仓库与 Flan-T5-Large 模型卡：<https://github.com/Liyan06/MiniCheck>、
  <https://huggingface.co/lytang/MiniCheck-Flan-T5-Large>
- NuExtract-2.0-2B：<https://huggingface.co/numind/NuExtract-2.0-2B>
- PaddleNLP UIE：<https://huggingface.co/PaddlePaddle/uie-base>
- tiny-graph-extractor：<https://github.com/rst0070/tiny-graph-extractor>
- Qwen3-4B：<https://huggingface.co/Qwen/Qwen3-4B>
