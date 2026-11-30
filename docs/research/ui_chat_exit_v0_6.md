# Phase 4D：知识库界面与 Chat 正式退出

> 日期：2026-11-30  
> 范围：Task 41  
> 约束：不删除历史会话数据；保留被知识增强复用的模型配置能力。

## 一、界面变化

- 主导航：`检索 / 知识库 / 数据 / 项目 / 更新`，移除“对话”入口。
- 删除 `ChatView.tsx`（聊天主页面），前端不再渲染任何对话界面。
- 新增 `KnowledgeView.tsx`：
  - 知识包查询：输入问题，展示正式知识、原文陈述与原文证据；
  - 知识页：按章节展示项目背景、资料来源、事实、参数、定义、关系、主题、
    待核验候选；
  - 空结果显示“没有可用正式知识”，不生成占位结论。
- “智能增强”设置移入知识库页：
  - 三种模式：软件本身 / 软件 + 本地模型 / 软件 + 外部大模型；
  - 模型、服务地址、API Key（密码框，留空不修改）、外部传输授权；
  - 保存后刷新 `/api/intelligence`，显示当前模式与知识抽取是否允许。
- 前端 API 删除 `ask / askStream / chatSessions / createChatSession /
  renameChatSession / deleteChatSession / chatSession`，不再有聊天专属前端调用。

## 二、效果

| 项目 | 变化 |
| --- | --- |
| 前端测试 | 22 → **17 passed**（移除 6 项对话测试，新增 1 项知识库测试） |
| `tsc --noEmit` | 通过 |
| 生产构建 | 通过；主 bundle 从 413.5 kB 降至 **226.1 kB**（gzip 128.7→71.5 kB） |

## 三、后端 Chat 生成链路删除

- 删除 `core/shiyuan/answer.py`、`planner.py`、`rerank.py`、`chat.py`；
  `/api/ask`、`/api/ask/stream`、`/api/chat/sessions*` 路由与 `AskPayload` 一并移除。
- 回答模型的设置读写迁移到 `core/shiyuan/model_settings.py`（`answer` 设置键与 DPAPI
  密钥格式不变），供知识增强与 Provider 复用，不丢失已有配置。
- 外部令牌白名单删除 `/api/ask`、`/api/ask/stream`，只保留检索、统计、知识包与知识页；
  `_EXTERNAL_POST_PATHS` 为空。
- 删除 `core/evals/answer_eval.py`、`core/tests/test_answer.py`、`test_answer_privacy.py`、
  `test_chat.py`；`test_projects/test_recall/test_ocr/test_knowledge/test_secrets_store/
  test_standalone/test_intelligence` 中对 `answer`/`chat` 的依赖改为 `model_settings` 或直接断言新行为。
- 历史会话表与数据保留不删（符合“不得未经授权删除历史会话数据”）；但不再有读写入口。

## 四、验证

| 项目 | 结果 |
| --- | --- |
| 后端全量 | **333 passed / 3 deselected**（共 336；3 项为 LibreOffice 无头转换环境用例） |
| 前端 | **17 passed** |
| `tsc --noEmit` + `npm run build` | 通过 |
| `/api/ask`、`/api/chat/*` | 已无路由（404） |

## 五、未完成

- Embedding 设置暂无界面入口（后端接口仍在），需要后续补回。
- 三模式设置尚未接入项目级策略编辑（只能显示当前 policy）。
- 历史会话数据的清理/导出未提供 UI；按约束保留原样。
