import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  libraries: vi.fn(),
  projects: vi.fn(),
  taskContext: vi.fn(),
  savedTasks: vi.fn(),
  saveTask: vi.fn(),
  resumeTask: vi.fn(),
  recordDecision: vi.fn(),
  deleteTask: vi.fn(),
  freshness: vi.fn(),
  search: vi.fn(),
  agentQuery: vi.fn(),
  answerSettings: undefined as unknown as ReturnType<typeof vi.fn> | undefined,
  saveAnswerSettings: vi.fn(),
}));

vi.mock("../api", () => ({
  api: mocks,
  formatTime: (value: string | null) => value ?? "—",
}));

vi.mock("../tauri", () => ({
  openFile: vi.fn(),
}));

import SearchView from "./SearchView";
import type { AgentEvent } from "../api";

const FRESHNESS = {
  stale: false,
  stale_files: 0,
  pending_jobs: 0,
  failed_jobs: 0,
  sources: [],
};

const SEARCH_RESULT = {
  query: "A 的成本",
  total: 0,
  strong: 0,
  items: [],
  index_level: "L1",
  content_hits: 0,
  truncated: false,
  stale: false,
  rewritten: null,
  vector_used: false,
  vector_model: null,
  vector_error: null,
};

const ANSWER_EVENTS: AgentEvent[] = [
  {
    type: "plan",
    sub_questions: [{ question: "A 的成本", queries: ["成本"] }],
    mode: "model",
  },
  { type: "step", id: 1, tool: "search", label: "检索「成本」", sub: 1 },
  { type: "step_done", id: 1, summary: "命中 2 段", ms: 12, count: 2 },
  { type: "step", id: 2, tool: "read", label: "读取「成本.md」", sub: 1 },
  { type: "step_done", id: 2, summary: "20 字", ms: 5, count: 1 },
  {
    type: "answer",
    mode: "model",
    note: null,
    answer: [["", "A 方案成本为 120 万。 [1]"]],
    citations: [{
      n: 1,
      location_id: "loc_1",
      asset_id: "asset_1",
      name: "成本.md",
      rel_path: "成本.md",
      ext: "md",
      page: null,
      range: { kind: "text", startOffset: 0, endOffset: 10 },
      snippet: "A 方案成本为 120 万",
      sub: 1,
    }],
    evidence: [{
      n: 1,
      cite: 1,
      location_id: "loc_1",
      name: "成本.md",
      rel_path: "成本.md",
      ext: "md",
      page: null,
      range: { kind: "text", startOffset: 0, endOffset: 10 },
      snippet: "A 方案成本为 120 万",
      sub: 1,
    }],
    gaps: ["B 的风险"],
    conflicts: ["两份记录口径不同"],
    files: [{
      name: "成本.md",
      rel_path: "成本.md",
      ext: "md",
      location_id: "loc_1",
      cited: 1,
    }],
  },
  { type: "done", usage: { steps: 2, reads: 1, chars: 20, ms: 1500, model_calls: 2 } },
];

beforeEach(() => {
  mocks.libraries.mockResolvedValue({ items: [] });
  mocks.projects.mockResolvedValue({ items: [] });
  mocks.savedTasks.mockResolvedValue({ items: [] });
  mocks.saveTask.mockReset();
  mocks.resumeTask.mockReset();
  mocks.recordDecision.mockReset();
  mocks.deleteTask.mockReset();
  mocks.freshness.mockResolvedValue(FRESHNESS);
  mocks.search.mockResolvedValue(SEARCH_RESULT);
  mocks.agentQuery.mockReset();
  mocks.saveAnswerSettings.mockReset();
  mocks.answerSettings = undefined;
});

async function ask() {
  render(<SearchView />);
  fireEvent.change(screen.getByLabelText("检索词"), { target: { value: "A 的成本" } });
  fireEvent.click(screen.getByRole("button", { name: "更多工具" }));
  fireEvent.click(screen.getByRole("button", { name: "智能回答" }));
}

describe("智能回答", () => {
  it("渲染执行步骤、回答、分歧与未找到", async () => {
    mocks.agentQuery.mockImplementation(async (_input, onEvent) => {
      ANSWER_EVENTS.forEach(onEvent);
    });

    await ask();

    expect((await screen.findAllByText(/A 方案成本为 120 万/)).length).toBeGreaterThan(0);
    expect(screen.getByText("拆成 1 个子问题 · 检索 1 次 · 阅读 1 段 · 2 秒")).toBeTruthy();
    expect(screen.getByText("分歧")).toBeTruthy();
    expect(screen.getByText("两份记录口径不同")).toBeTruthy();
    expect(screen.getByText("未找到")).toBeTruthy();
    expect(screen.getByText("B 的风险")).toBeTruthy();
    expect(screen.getByText("参考文件")).toBeTruthy();
  });

  it("点击引用角标会高亮对应证据", async () => {
    mocks.agentQuery.mockImplementation(async (_input, onEvent) => {
      ANSWER_EVENTS.forEach(onEvent);
    });

    await ask();
    expect((await screen.findAllByText(/A 方案成本为 120 万/)).length).toBeGreaterThan(0);

    const citations = screen.getAllByRole("button", { name: "1" });
    fireEvent.click(citations[0]);

    await waitFor(() => {
      expect(document.querySelector(".search-result.is-highlighted")).toBeTruthy();
    });
  });

  it("推送 error 事件时显示失败原因", async () => {
    mocks.agentQuery.mockImplementation(async (_input, onEvent) => {
      onEvent({ type: "error", message: "模型不可用" });
    });

    await ask();
    expect(await screen.findByText(/智能回答失败：模型不可用/)).toBeTruthy();
  });

  it("点检索会隐藏智能回答区域", async () => {
    mocks.agentQuery.mockImplementation(async (_input, onEvent) => {
      ANSWER_EVENTS.forEach(onEvent);
    });

    await ask();
    expect((await screen.findAllByText(/A 方案成本为 120 万/)).length).toBeGreaterThan(0);
    expect(screen.getByRole("region", { name: "智能回答" })).toBeTruthy();

    fireEvent.change(screen.getByLabelText("检索词"), { target: { value: "成本" } });
    fireEvent.click(screen.getByRole("button", { name: "检索" }));

    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "智能回答" })).toBeNull();
    });
  });

  it("未配置模型时显示降级提示", async () => {
    mocks.agentQuery.mockImplementation(async (_input, onEvent) => {
      ANSWER_EVENTS.forEach((event) =>
        onEvent(event.type === "answer" ? { ...event, mode: "fallback" } : event));
    });

    await ask();
    expect(
      await screen.findByText("未配置可用模型，以下为按检索结果整理的内容。"),
    ).toBeTruthy();
  });

  it("未配置大模型时弹出配置指引，填写大模型地址保存后自动发起回答", async () => {
    mocks.answerSettings = vi.fn().mockResolvedValue({
      provider: "extractive",
      base_url: "",
      model: "",
      allow_cloud: false,
      top_k: 6,
      has_key: false,
    });
    mocks.saveAnswerSettings.mockResolvedValue({
      provider: "openai",
      base_url: "https://api.deepseek.com/v1",
      model: "deepseek-chat",
      allow_cloud: true,
      top_k: 6,
      has_key: true,
    });
    mocks.agentQuery.mockImplementation(async (_input, onEvent) => {
      ANSWER_EVENTS.forEach(onEvent);
    });

    await ask();

    const dialog = await screen.findByRole("dialog", { name: "配置大模型" });
    expect(mocks.agentQuery).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("大模型服务地址"), {
      target: { value: "https://api.deepseek.com/v1/" },
    });
    fireEvent.change(screen.getByLabelText("模型名称"), {
      target: { value: "deepseek-chat" },
    });
    fireEvent.change(screen.getByLabelText("API Key"), {
      target: { value: "sk-demo-123" },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存并继续回答" }));

    await waitFor(() => {
      expect(mocks.saveAnswerSettings).toHaveBeenCalledWith({
        provider: "openai",
        base_url: "https://api.deepseek.com/v1",
        model: "deepseek-chat",
        allow_cloud: true,
        api_key: "sk-demo-123",
      });
    });
    expect((await screen.findAllByText(/A 方案成本为 120 万/)).length).toBeGreaterThan(0);
    expect(dialog.isConnected).toBe(false);
  });
});


describe("任务资料", () => {
  it("沿用知识库，按项目收集证据，变更范围后清空旧资料", async () => {
    mocks.libraries.mockResolvedValue({ items: [{ library_id: "lib", name: "资料库", file_count: 1 }] });
    mocks.projects.mockResolvedValue({ items: [{ project_id: "p1", kind: "standard", name: "实验组" }] });
    mocks.taskContext.mockResolvedValue({
      goal: "检索实验", hard_constraints: ["成本"], meta: { notice: "仅供核对" },
      missing_evidence: [{ topic: "成本", reason: "no_match" }],
      evidence: [{ name: "实验报告.md", n: 1, chunk_id: "c1", asset_id: "a1",
        snippet: "试验样本共 32 组", topics: ["检索实验"], pending_update: true }],
    });
    render(<SearchView />);
    await screen.findByText(/资料库（1 个文件）/);
    fireEvent.change(screen.getByLabelText("知识库"), { target: { value: "lib" } });
    fireEvent.change(screen.getByLabelText("检索词"), { target: { value: "检索实验" } });
    fireEvent.click(screen.getByRole("button", { name: "更多工具" }));
    fireEvent.click(screen.getByText("整理任务资料"));
    fireEvent.change(await screen.findByLabelText(/限定项目/), { target: { value: "p1" } });
    fireEvent.change(screen.getByLabelText(/待核对的关键词/), { target: { value: "成本" } });
    fireEvent.click(screen.getByText("收集证据"));
    expect(await screen.findByText(/试验样本共 32 组/)).toBeTruthy();
    expect(screen.getByText(/未找到可用片段 · 成本/)).toBeTruthy();
    expect(mocks.taskContext).toHaveBeenCalledWith({
      goal: "检索实验", hard_constraints: ["成本"], project_id: "p1", source_id: "lib",
    });
    fireEvent.change(screen.getByLabelText("知识库"), { target: { value: "" } });
    expect(screen.queryByText(/试验样本共 32 组/)).toBeNull();
  });
});

describe("继续本地任务", () => {
  const task = { task_id: "task_demo", goal: "复盘实验", hard_constraints: [], mcp_enabled: false,
    revision: 1, project_id: null, source_id: null, max_chars: 4000 };
  const context = { ...task, meta: { notice: "仅供核对" }, missing_evidence: [],
    coverage: [{ topic: task.goal, documents: 1, references: [1] }],
    evidence: [{ n: 1, name: "试验.md", topics: [task.goal], location_id: "l", asset_id: "a",
      version_id: "v", chunk_id: "c", snippet: "实验样本不足" }] };
  const decision = { goal: task.goal, decision_id: "d", decision: "暂缓训练", rationale: "样本不足",
    next_step: "重新采样", created_at: "2026-12-14", evidence_refs: [
      { name: "试验.md", version_id: "v", chunk_id: "c", location_id: "l", state: "changed" },
    ] };
  it("保存、记录决定，再次打开时显示证据变化", async () => {
    mocks.saveTask.mockResolvedValue(task);
    mocks.resumeTask.mockResolvedValueOnce({ task, context, decisions: [] })
      .mockResolvedValue({ task: { ...task, revision: 2 }, context, decisions: [decision] });
    mocks.recordDecision.mockResolvedValue({ ...task, revision: 2 });
    const view = render(<SearchView />);
    fireEvent.click(screen.getByRole("button", { name: "更多工具" }));
    fireEvent.click(screen.getByRole("button", { name: "整理任务资料" }));
    fireEvent.change(screen.getByLabelText("任务目标"), { target: { value: task.goal } });
    const save = screen.getByText("保存任务") as HTMLButtonElement;
    await waitFor(() => expect(save.disabled).toBe(false));
    fireEvent.click(save);
    await screen.findByText("实验样本不足");
    expect(mocks.saveTask).toHaveBeenCalledWith(expect.objectContaining({ mcp_enabled: false }), undefined);
    fireEvent.click(screen.getByText("记录这次决定"));
    fireEvent.change(screen.getByLabelText("决定"), { target: { value: decision.decision } });
    fireEvent.change(screen.getByLabelText("理由"), { target: { value: decision.rationale } });
    fireEvent.click(screen.getByLabelText(/试验.md.*实验样本不足/));
    fireEvent.click(screen.getByText("保存决定"));
    await screen.findByText("已记录决定及依据。");
    expect(mocks.recordDecision).toHaveBeenCalledWith(task.task_id, expect.objectContaining({
      references: [{ location_id: "l", version_id: "v", chunk_id: "c" }], revision: 1,
    }));
    view.unmount();
    mocks.savedTasks.mockResolvedValue({ items: [task] });
    render(<SearchView />);
    fireEvent.click(screen.getByRole("button", { name: "更多工具" }));
    fireEvent.click(screen.getByRole("button", { name: "整理任务资料" }));
    await screen.findByRole("option", { name: task.goal });
    fireEvent.change(screen.getByLabelText("已保存任务"), { target: { value: task.task_id } });
    expect(await screen.findByText(/版本或文件已变/)).toBeTruthy();
    expect((screen.getByLabelText(/复制时附带/) as HTMLInputElement).checked).toBe(false);
    expect(screen.getByText(/重新采样/)).toBeTruthy();
  });

  it("共享和删除都需显式确认", async () => {
    mocks.savedTasks.mockResolvedValue({ items: [task] });
    mocks.resumeTask.mockResolvedValue({ task, context, decisions: [] });
    mocks.saveTask.mockResolvedValue({ ...task, revision: 2, mcp_enabled: true });
    mocks.deleteTask.mockResolvedValue({ deleted: true });
    render(<SearchView />);
    fireEvent.click(screen.getByRole("button", { name: "更多工具" }));
    fireEvent.click(screen.getByRole("button", { name: "整理任务资料" }));
    await screen.findByRole("option", { name: task.goal });
    fireEvent.change(screen.getByLabelText("已保存任务"), { target: { value: task.task_id } });
    fireEvent.click(await screen.findByText("共享给 MCP"));
    expect(mocks.saveTask).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("确认共享"));
    expect(await screen.findByText("复制 MCP 参数")).toBeTruthy();
    fireEvent.click(screen.getByText("删除任务"));
    expect(mocks.deleteTask).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("确认删除任务"));
    expect(await screen.findByText(/已删除任务及决策记录/)).toBeTruthy();
    expect(screen.queryByText("复制 MCP 参数")).toBeNull();
  });
});
