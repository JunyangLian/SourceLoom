import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  libraries: vi.fn(),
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
  mocks.freshness.mockResolvedValue(FRESHNESS);
  mocks.search.mockResolvedValue(SEARCH_RESULT);
  mocks.agentQuery.mockReset();
  mocks.saveAnswerSettings.mockReset();
  mocks.answerSettings = undefined;
});

async function ask() {
  render(<SearchView />);
  fireEvent.change(screen.getByLabelText("检索词"), { target: { value: "A 的成本" } });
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

