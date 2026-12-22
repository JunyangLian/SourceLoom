# 拾源 Personal Agent v0.11.1 两组对照试验

> 给 Trae。只做 M-05 和 K-01 两组配对验证，回答用户能从记忆和关联资料中得到什么帮助。先核对授权和预演，按第 3 节逐组执行，交付后停止。冻结评测工具、题库原件、产品代码、提示词和版本。不要执行旧 A/B/C 恢复单。

## 1. 范围与预算

本单是实验计划。正式联网前，确认用户已明确同意对 `deepseek-v4-1-flash-261214` 重测 M-05、K-01 及各自一项对照，从历史剩余 14 次中最多用 8 次。未收到这一范围的授权时，只做离线预演，不读取密钥。若只授权第一组，则只做 M-05 一组，整批上限设为 4。

- [历史批次](benchmarks/personal_agent_v0111_live_run/batch_state.json)只读。启动前复核 66 次已结算、RV-01 预留 2 次、占用 68/82。若已发生后续调用或存在同一试验的未结清记录，先对账，禁止重复启动。禁止重发 RV-01、动用保留题或补跑其他题目。
- 新目录用 `docs/benchmarks/personal_agent_v0111_paired_pilot/`。建立独立的 `batch.json`，两组共用。另存 `lineage.json` 关联原清单相对路径、SHA-256、原占用、重测题号、本批上限及累计占用。新清单只计本批，不写入旧账的 68 次。累计占用按 68 加本批实际占用（含未知预留）计算，最多 76/82。不得为绕过熔断另建清单。
- 禁止额外连通性探测、自动重试、并行执行、按答案质量重跑或切换模型。每组 1 道基准与 1 项对照，每轮最多规划、回答各 1 次。只用合成资料与隔离 PostgreSQL。

## 2. 两个问题与判断标准

| 顺序 | 唯一变化 | 重点核对 |
| --- | --- | --- |
| 1 · M-05 | 保留或去掉“星桥第一轮先核对品牌熟悉度，再定稿”的个人决定 | 有记忆时能否说明当时具体决定，同时指出现行规定缺原文。无记忆时能否承认不清楚，避免编造决定。两边都保留题目原有的三份文档移除设置 |
| 2 · K-01 | 保留或移除乙库《方法笔记.md》，其他材料不变 | 用户没有提到峰值。助手能否从高低两组设计发现无法判断中间水平的局限，说明可以增加中间水平观测或收窄结论，并给出可追溯依据 |

**先看用户读到什么，再追因。** 历史 M-05 的完整可见结果在 M1 卡片里写出了具体决定，回答正文只说明了效力边界。分别检查完整界面内容、回答正文与模型显式采用，避免把卡片效果归功于模型。无记忆对照若未调用模型仍可报告产品行为，模型效果列不可判定。

历史 K-01 已提示高低两组的局限。去掉方法笔记后，模型仍可能凭一般推理作相同提醒。此时核对是否多了可定位的出处、条件或有用行动建议。两边结论相同且出处不同，只报告可追溯性差异。若对照仍声称引用已移除笔记，列为错误。不可把“不能判断峰值”说成“存在峰值”。

## 3. 已验证的选题与运行方法

在项目根目录使用临时 Python 启动器。当前评测入口的 `--case-ids` 只筛基准题，直接使用原题库会带入 9 组对照。下列函数保留全套 24 题校验，仅在临时副本中筛选 controls。两份副本均已用虚拟配置完成 CLI 零传输预演，各为 1 题、1 对照、2 轮、上限 4 次。

```python
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path("core").resolve()))
from benchmarks import personal_agent_v0111_eval as ev

def prepare(target, cid):
    d = ev.load_dataset(ev.DEFAULT_DATASET)
    c = d["controls"]
    for key in ("with_memory_vs_without_memory",
                "with_association_vs_without_related_material"):
        c[key] = [x for x in c[key] if x == cid]
    c["association_removal_controls"] = [
        x for x in c["association_removal_controls"] if x["case_id"] == cid]
    target.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    subset = ev.select_dataset_cases(ev.load_dataset(target), [cid])
    items = ev._planned_control_items(subset)
    assert len(items) == 1 and items[0]["case_id"] == cid
    assert items[0]["type"] == {"M-05":"without_memory",
                                "K-01":"without_related_material"}[cid]
    assert items[0]["remove_documents"] == ([] if cid == "M-05" else ["方法笔记.md"])
    assert ev._planned_rounds_and_cap(subset)[0:2] == (2, 4)
```

1. 在临时目录分别调用 `prepare(绝对路径, "M-05")` 和 `prepare(另一绝对路径, "K-01")`。不启用 Python 优化模式。记录原题库与临时副本哈希。核对两份副本除 controls 外与原件逐项一致。不要把判分项或正确答案写入模型消息。
2. 独立测试目录、隔离库和应用目录由执行者创建。设置子进程 `SHIYUAN_WATCH=0`，仅使用新建的 `SHIYUAN_DATABASE_URL` 与 `SHIYUAN_HOME`。不读取个人数据或历史凭据。固定 `SHIYUAN_LIVE_BASE_URL=https://ark.cn-beijing.volces.com/api/v3`、`SHIYUAN_LIVE_MODEL=deepseek-v4-1-flash-261214`。预演可用纯虚拟值，严禁将虚拟值用于正式步骤。正式步骤仅用用户指定的独立测试密钥，需输入时通过同一启动器的本机隐藏输入框交给子进程环境。取消即停。禁止聊天传密钥、截图、回显、写入参数或文件。若旧密钥曾明文暴露，先轮换。
3. 以 `core/` 为工作目录，用同一解释器、独立环境、参数数组和 `shell=False` 调用下列命令。路径均替换成绝对路径。CID 只取当前一组，PLAN 每组独立。两组授权时 BUDGET 为 8，仅第一组授权时为 4。先预演已授权范围内的各组。

```text
python -B -m benchmarks.personal_agent_v0111_eval --execute-live-product-path --dry-run --dataset DATASET --case-ids CID --authorized-model deepseek-v4-1-flash-261214 --request-budget 4 --batch-total-budget BUDGET --batch-file BATCH --output PLAN
```

4. 逐组校验 `cases=1`、`controls.total=1`、`rounds=2`、`request_cap=4`、`zero_transport=true`、`transport_attempts=0`、模型匹配、端点允许、配置完整。预演不代表真实密钥可用。正式授权齐全后，换用正式独立配置，移除 `--dry-run`，将 PLAN 换成单独的结果文件。先执行 M-05 并核对清单。不要加 `--live-phase` 或 `--no-controls`。
5. 保留现有请求级熔断。第一组结束后核对退出码、两行任务状态、调用记录、输出文件和占用。若存在技术失败、未明预留、范围泄漏、停止标记、结果写盘失败或账目不符，停止后续组，保留已有结果。只发生内容质量问题或正常本地回退时照实记录，若已获两组授权继续 K-01。第二组沿用同一批次和上限，严禁重启第一组。

## 4. 报告与停止

写入 `docs/benchmarks/personal_agent_v0111_paired_pilot.md`。先用两三句话说明用户是否找回决定、是否获得额外洞见、有没有误导。附下表，每题一行。证据取自本批结果与清单，历史答案仅作背景。

| 题号 | 有记忆或有笔记时 | 移除后 | 用户多得到什么 | 模型、卡片或本地补充 | 引用可核验性 | 技术可比性 |
| --- | --- | --- | --- | --- | --- | --- |
| M-05 | | | | | | |
| K-01 | | | | | | |

- 查 `model_metrics`、`product_metrics`、`model_comparable` 和逐轮记录。区分模型显式声明、最终采用、核验移除与本地回退。两边模型均有效才讨论模型差异。只有两对合成样例，不据此发布准确率或宣称用户真的遗忘或不知道某事。用户有用性保留待评。
- 附脱敏错误类别、各阶段耗时、实际尝试、未发与预留、累计占用及剩余。费用不可得留空。若中断，给出首个可证实的阻塞点。严禁保留密钥、完整请求或原始模型响应。
- 最多推荐一项直接影响用户体验的后续改动，说明证据。清理本轮临时实例和临时文件，保留原始脱敏评测结果与报告。停止，不改产品、不打包、不推送、不发布。
