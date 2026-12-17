# 拾源 Personal Agent Beta 5.0 个人试用包交付

2026 年 12 月 17 日 · 给反重力 · Windows x64 本地试用

> 请在当前工作区完成下方一处界面修复，验证后构建独立归档的 Beta 5.0 试用安装包。交付后等待用户自行安装体验。不要安装或覆盖当前桌面环境，不发布、不上传、不访问个人知识库，不进入 Beta 5.1。

## 1. 当前状态

[X7 修复报告](benchmarks/personal_agent_beta5_x7_fix.md) 中四组原始对照和两项新增测试均已独立复跑通过。此次独立复核共实际运行后端续接 26 项、前端 84 项。后端回归范围收集到 136 项，完整实跑结果见原报告。本次没有再次调用外部模型。

还需处理返回结果之后的一个界面状态。若用户点击查看原文时发现材料撤出，原页面已经暂停模型建议，但“材料与变化”下面的 gaps 仍可能保留模型复述的旧事实。复现时仅在现有 X7 前端模拟响应中加入“尚需确认作答时间小于30秒的样本数量。”，撤出后原测试的“不再出现小于30秒”断言失败。

## 2. 合入已验证的界面补丁

先看 git status。撰写时 HEAD 为 cc22a68，Beta 源码有尚未提交的工作区文件。保留现有工作，不要仅从 HEAD 重建。仓库根目录下执行下列命令。

```powershell
$patch = 'docs/fixtures/personal_agent_beta5_preview_gaps.patch'
git apply --check $patch
if ($LASTEXITCODE -ne 0) { throw '请核对补丁是否已应用或上下文是否变化' }
git apply $patch
if ($LASTEXITCODE -ne 0) { throw '未能应用补丁' }
Push-Location desktop
try {
    npm.cmd run test -- --silent --reporter=dot
    if ($LASTEXITCODE -ne 0) { throw '前端回归未通过' }
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw '前端构建未通过' }
} finally { Pop-Location }
```

[补丁](fixtures/personal_agent_beta5_preview_gaps.patch)只涉及 ResumePanel.tsx 与 ResumePanel.test.tsx。在副本中已通过 7 项组件测试和 tsc --noEmit，尚未合入产品代码。若源码变化，先核对差异再按同一行为手动合并。若已合入，不要重复应用。

验证模型辅助结果在预览复核发现撤出、任务版本或范围失效、复核请求失败时同步清空旧 gaps。当前接口把本地和模型生成的缺口合并在同一列表，所以这时保守清空整组，重新整理后生成新结果。纯本地模式保留原行为。确保旧建议、旧提示都消失，同时仍可打开另一份有效材料，输入与手动草稿保留。

## 3. 打包和验证

1. 参考 [README 的 Windows 构建步骤](../README.md) 与 [Beta 4.1 打包记录](benchmarks/personal_agent_beta41_trial.md)。将 PyInstaller、Cargo、临时目录放在 D 盘独立 ASCII 目录，先检查空间。以当前源码重新生成 onedir 核心，确保桌面端实际打包的资源指向这次产物。保留旧安装包和已有构建配置。
2. 独立 SHIYUAN_HOME、专用 PostgreSQL、独立端口、关闭目录监听，启动打包后的 shiyuan-core.exe。检查健康、鉴权、入库和 POST /api/personal-agent/resume。用合成材料核对唯一任务直达、歧义选择、撤出后无旧摘录、现有手动入口可用。无需再传资料给外部模型。结束后确认仅本轮临时服务已停止。
3. 用 Tauri 生成 NSIS x64 安装程序。检查前端构建产物包含“接着上次做”及“已暂停旧建议”。有隔离 Windows 环境时可以在其中验证安装启动。仅验证侧车时明确标注原生安装未验证。
4. 新产物建议归档到 `dist/pa-beta5-trial/SourceLoom_0.9.0-pa-beta5-trial_x64-setup.exe`。附 SHA256SUMS.txt、BUILD_INFO.txt 和简短试用说明。记录准确字节数、构建时间、HEAD、未提交改动、实际模型与接口验证范围。核对旧版及 Beta 4.1 安装包未变。若目录已有同名包，另建时间戳子目录。
5. 回复用户时给出新安装包的确切路径、校验值、已验证范围和试用步骤。当前桌面设置为版本 0.9.0、应用标识 app.shiyuan.desktop、perMachine 安装。单独归档文件名不提供并行安装或数据隔离。保留旧环境时应在安装前备份或使用隔离系统。不要在用户机器运行安装向导。

## 4. 用户试用记录

用三到五个自然中断过的任务体验。可从论文修改、项目开发、日常事务各选一项。先保存一次进度，隔天再用自己习惯的语言提问。有条件时交替使用相近难度的本地与模型辅助任务。记录从提问到打开正确原文的时间，不能只看接口耗时。

| 任务 | 模式 | 首次打开正确材料用时 | 是否找错或需纠正 | 建议是否采纳 | 实际节省或新增的步骤 |
|---|---|---|---|---|---|
| | | | | | |
| | | | | | |
| | | | | | |

若找不到原文，直接记为失败。若还没有合适的任务历史，记录建立第一条进度是否麻烦。试用结束后根据实际使用决定下一步，暂不新增后台监控、自动采集或新规则。
