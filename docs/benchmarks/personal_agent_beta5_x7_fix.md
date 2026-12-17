# Personal Agent Beta 5.0 引用依赖一致性修复报告（X7 收尾）

- 任务书：[PERSONAL_AGENT_BETA5_X7_HANDOFF_20261217.md](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/docs/PERSONAL_AGENT_BETA5_X7_HANDOFF_20261217.md)
- 上轮复核报告：[personal_agent_beta5_review_fixes.md](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/docs/benchmarks/personal_agent_beta5_review_fixes.md)（原基线 [personal_agent_beta5_resume.md](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/docs/benchmarks/personal_agent_beta5_resume.md) 保持未改）
- 日期：2026-12-17
- 范围：严格停留在 **Beta 5.0** 可靠性收尾，不扩充规则体系、不开发 Beta 5.1、不变更数据库 Schema、不新增模型调用或自动采集。

---

## 1. X7 修复前后对照（受控替身 + 隔离 PostgreSQL 18.7）

| 用例 / 场景 | 修复前行为 | 修复后行为与实测 | 结果 |
| --- | --- | --- | --- |
| `(False, "E1")`：未撤出，正文按 `E2`，仅申报 `["E1"]` | `evidence_ids == ["E1"]`，`basis` 只列 `E1《研究草稿.md》`（失败） | 合并有效引用为 `evidence_ids == ["E1", "E2"]`，`basis` 为 `依据：E1《研究草稿.md》、E2《组会意见.md》…` | **通过** |
| `(True, "E1")`：Step 2 处理中撤出 `E2`，仅申报 `["E1"]` | 响应已移出 `E2`，仍保留 `assisted` 与 `E2`、“小于30秒”建议（失败） | Stage 5 检测本轮入模片段已撤出，零重试直接弃用旧模型建议，退回 `local / partial`，`E2` 进 `evidence_changes`，无 `E2` 与“小于30秒” | **通过** |
| `(False, "E2")`：未撤出，申报 `["E2"]` | `assisted`，`evidence_ids == ["E2"]` | 保持 `assisted`，`evidence_ids == ["E2"]`，建议与有效证据一致 | **通过** |
| `(True, "E2")`：Step 2 中撤出 `E2`，申报 `["E2"]` | 退回 `local`，提示偏狭义“上次引用的材料…” | 退回 `local / partial`，文案改为中性“相关材料（…）状态已变化或已撤出…”，无旧建议与“小于30秒” | **通过** |
| `test_withdrawn_fact_without_citation_id`（新增）：撤出 `E2`，模型只复述“小于30秒”且 `action`/`basis`/`gaps` 全未写 `E2` | 仅凭编号引用检查无法拦住无编号事实回显 | `drifted=True` 覆盖所有入模片段变化；整条丢弃模型建议与模型 `gaps`，清空 `model_selected=False`，无二次计费，仅留有效 `E1` | **通过** |

---

## 2. 本轮最小改动清单

1. [resume_model.py](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/core/shiyuan/personal_agent/resume_model.py)
   - 新增 `_PAREN_E_ID_RE` 与 `_extract_valid_evidence_mentions`，在保留 `E99` 非法编号拦截与原文自带型号（如 `SL-500`、正文 `E500`）保护的前提下，扫描 `action`、`raw_basis`、`gaps` 中实际使用的有效编号并合并进 `selected_ids`，据此确定性生成 `controlled_basis`。
2. [resume.py](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/core/shiyuan/personal_agent/resume.py)
   - Stage 5：本轮送入 Step 2 的任一片段（无论 `saved` 或 `found`、无论是否在 `selected_ids`）在最终 `review_selection` 中非 `current` 或版本/内容摘要漂移时，直接置 `drifted = True`；补充 `selected_ids ⊆ final_evidence.ids` 兜底不变量；退回本地时清空所有 `model_selected=False` 与模型建议、`gaps`，不重调模型。
   - `_local_suggestion`：存在新找来源状态变更时采用中性“相关材料状态已变化或已撤出”提示。
3. [ResumePanel.tsx](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/desktop/src/personal-agent/ResumePanel.tsx)
   - `handleVerifiedPreview`（X6+X7）：当当前展示的是 `source === "model"` 建议时，点击任意材料发现状态失效或撤出即撤销该模型建议、显示“已暂停旧建议”并清空 `model_selected`，覆盖模型只复述事实而未点名编号的情况，保留未失效材料可继续预览及用户输入/草稿。
4. 测试同步（严格不降低验收标准）
   - [test_personal_agent_resume.py](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/core/tests/test_personal_agent_resume.py)：R01 依据任务书 #3 更新为断言同时记录实际提及的 `["E2", "E1"]` 与 `controlled_basis`，其余辅助模式断言保持不变。
   - [test_personal_agent_resume_x7.py](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/core/tests/test_personal_agent_resume_x7.py)：完整保留原 4 组参数化对照，新增无编号复述撤出事实回退及合并同步 `model_selected` 测试。
   - [ResumePanel.test.tsx](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/desktop/src/personal-agent/ResumePanel.test.tsx)：新增前端 X7 用例。

---

## 3. 回归验证结果（收集与实跑分别记录）

- **前文测试文件名更正**：已同步更正 [personal_agent_beta5_review_fixes.md](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/docs/benchmarks/personal_agent_beta5_review_fixes.md) §3.1；当前 `core/tests/test_personal_agent*.py` 实际枚举为 10 个文件（原 9 个 + 本轮 `test_personal_agent_resume_x7.py`）：`test_personal_agent.py`、`test_personal_agent_beta32.py`、`test_personal_agent_beta41.py`、`test_personal_agent_compare.py`、`test_personal_agent_compare_audit.py`、`test_personal_agent_decisions.py`、`test_personal_agent_evidence.py`、`test_personal_agent_resume.py`、`test_personal_agent_resume_review.py`、`test_personal_agent_resume_x7.py`。
- **X7 专项验证**（隔离 PG 18.7，端口 `56895`，`SHIYUAN_WATCH=0`）：
  - `python -B -m pytest -q -s tests/test_personal_agent_resume_x7.py --tb=short` → **`6 passed, 1 warning in 21.67s`**
- **全量后端枚举范围**（`Get-ChildItem -LiteralPath tests -Filter 'test_personal_agent*.py' -File` + `test_agent.py`、`test_task_context.py`、`test_smart_search.py`、`test_knowledge.py`、`test_api_auth.py`）：
  - 收集阶段（`--collect-only -q`）：**`136 tests collected in 5.51s`**（原基线 130 项 + X7 6 项）
  - 实际执行（`pytest -q ... --tb=short`）：**`136 passed, 1 warning in 339.16s`**（0 failed、0 skipped）
- **前端回归与构建**（`desktop`）：
  - `npm.cmd run test -- --silent --reporter=dot` → **`Test Files 9 passed (9)`，`Tests 84 passed (84)`，`45.86s`**
  - `npm.cmd run build`（`tsc --noEmit && vite build`）→ **通过**（87 modules transformed，2.69s）
- **代码格式检查**：`git -c core.safecrlf=false diff --check` 退出码 `0`。

---

## 4. 遗留边界与个人试用观察清单

- **遗留说明**：本轮 X7 与此前 X1–X6 异常注入使用隔离样例与受控替身（此前已用方舟 `deepseek-v4-1-flash-261214` 跑通 L1–L7 合成语料联网实测）；真实个人知识库上的端到端体验与耗时收益尚待个人试用验证；X7 未另发外部模型请求，当 `E2`（`origin="found"`）被取消入库撤出时，底层 `review_selection` 返回的名称字段为 `location_id` 占位标识，纯本地退回提示会展示该位置标识（如 `loc_xxx`）以免泄漏已撤出文件名/路径，不影响拦截正确性。
- **个人试用观察清单（停在 Beta 5.0，观察 3–5 个真实中断任务）**：
  1. 首次打开并定位到正确关键材料所需时间（秒）；
  2. 系统推荐或摘要是否出现误匹配、过时依据，是否需要用户手动纠错；
  3. “接下来做什么”中的模型或本地建议最终是否被用户直接采用；
  4. 对比开启模型增加的等待耗时（约 6–12 秒）与纯本地瞬时展示，模型调用是否确实换来更快恢复工作上下文。
