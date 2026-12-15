# Smart Search 评测集 `smart_search_v0_1`

本目录为可完全脱离个人资料库复现的智能检索评测集（用于对比 `rules`、`mock` 与 `live` 外部模型净收益）：

- 生成器：`python core/benchmarks/datasets/smart_search_v0_1/build_corpus.py`
- 语料规模：28 份真实多格式文件（`.pdf`、`.docx`、`.xlsx`、`.html`、`.md`），覆盖多页论文、多工作表台账、草稿/模板干扰项、参考文献仅提及、明确未采用及半条件拆分反例；`C03_large_pool_180plus` 运行时在隔离临时副本中额外生成 180 份干扰文件以触发 `_pool` 候选截断逻辑（>160 份）。
- 案例数量：**30 个案例**（6 类 × 5 题），固定划分为 **18 个开发案例（`dev`）** 与 **12 个留出案例（`holdout`）**：
  1. `cross_and_multipage`：跨页与多条件合并（含 >160 候选池）
  2. `negation_and_or`：否定作用范围、备选组、排除方法与格式
  3. `preference`：多偏好排序与硬条件边界
  4. `colloquial_and_bilingual`：自然口语、长因果问法、引号与中英文
  5. `followup_and_resume`：多轮追加、移除与重开（验证 0 额外模型调用）
  6. `no_full_match`：无完全匹配反例（验证零误报率）
