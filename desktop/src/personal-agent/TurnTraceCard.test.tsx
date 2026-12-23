import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import TurnTraceCard from "./TurnTraceCard";
import type { TraceSummary, TurnTraceDetail } from "./types";

function makeSummary(overrides: Partial<TraceSummary> = {}): TraceSummary {
  return {
    trace_id: "trace_1",
    execution_mode: "direct",
    doc_count: 3,
    steps_count: 4,
    excluded_count: 1,
    excluded_draft_count: 1,
    memory_recalled_count: 1,
    memory_used_count: 1,
    verified_passed: 4,
    verified_blocked: 0,
    verified_total: 4,
    has_blocked: false,
    ...overrides,
  };
}

function makeDetail(overrides: Partial<TurnTraceDetail> = {}): TurnTraceDetail {
  return {
    trace_id: "trace_1",
    conversation_id: "conv_1",
    message_id: "msg_1",
    request_id: "req_1",
    execution_mode: "direct",
    steps: [
      { kind: "tool", tool: "search_kb", status: "ok", summary: "检索命中 2 条", hits: 2, elapsed_ms: 12, docs: ["正式通知.md"] },
      { kind: "tool", tool: "read_chunk_window", status: "ok", summary: "读取 E1 原文窗口 66 字", hits: 1, elapsed_ms: 1 },
      { kind: "memory", tool: "recall_memory", status: "ok", summary: "付款顺序偏好", hits: 1, elapsed_ms: 0, memory_code: "M1", memory_state: "used" },
      { kind: "verification", tool: "verification", status: "passed", summary: "核验通过 4 条", hits: 4, elapsed_ms: 0 },
    ],
    excluded_sources: [
      { name: "采购讨论稿_v1.docx", state: "draft", reason: "draft", notice: "尚未批准讨论稿，不作为现行依据" },
    ],
    verification: { passed: 4, blocked: 0, repair_attempted: false, issues: [] },
    usage: {
      calls: 2, input_tokens: 900, output_tokens: 120, estimated_cost: 0.001,
      models_used: ["stub-main-model"], by_model: [],
    },
    trace_summary: makeSummary(),
    created_at: "2026-12-23T10:00:00+08:00",
    ...overrides,
  };
}

function openDetails() {
  const details = screen.getByLabelText("过程与核验工作单") as HTMLDetailsElement;
  details.open = true;
  fireEvent(details, new Event("toggle"));
  return details;
}

describe("TurnTraceCard 过程与核验工作单", () => {
  it("默认折叠为一行摘要，展开后加载并展示四块明细", async () => {
    const onLoad = vi.fn().mockResolvedValue(makeDetail());
    render(<TurnTraceCard summary={makeSummary()} onLoadDetail={onLoad} />);

    expect(screen.getByText(/检索 3 份文档 · 排除 1 份草稿 · 采纳 1 条记忆 · 核验 4\/4 通过/)).toBeTruthy();
    openDetails();
    await waitFor(() => expect(onLoad).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("检索与工具步骤（4）")).toBeTruthy();
    expect(screen.getByText("《采购讨论稿_v1.docx》")).toBeTruthy();
    expect(screen.getByText("尚未批准讨论稿，不作为现行依据")).toBeTruthy();
    expect(screen.getByText("M1")).toBeTruthy();
    expect(screen.getByText("已采用")).toBeTruthy();
    expect(screen.getByText("通过 4 条 · 拦截 0 条")).toBeTruthy();
  });

  it("空态诚实展示无步骤与无记忆，被拦截项高亮", async () => {
    const detail = makeDetail({
      steps: [
        { kind: "verification", tool: "verification", status: "blocked", summary: "最终答复未通过核验", hits: 0, elapsed_ms: 0 },
      ],
      excluded_sources: [],
      verification: {
        passed: 0, blocked: 1, repair_attempted: true,
        issues: [{ kind: "status_upgrade", detail: "把讨论稿表述为现行规定" }],
      },
    });
    const summary = makeSummary({
      steps_count: 1, excluded_count: 0, excluded_draft_count: 0,
      memory_recalled_count: 0, memory_used_count: 0,
      verified_passed: 0, verified_blocked: 1, verified_total: 1, has_blocked: true,
    });
    const { container } = render(<TurnTraceCard summary={summary} detail={detail} />);
    openDetails();
    expect(screen.getByText("未召回个人记忆")).toBeTruthy();
    expect(screen.getByText("无排除资料")).toBeTruthy();
    expect(screen.getByText("把讨论稿表述为现行规定")).toBeTruthy();
    expect(container.querySelectorAll(".pa-trace-blocked").length).toBeGreaterThanOrEqual(2);
  });

  it("无步骤详情时展示暂无过程轨迹", () => {
    const detail = makeDetail({ steps: [], excluded_sources: [] });
    render(<TurnTraceCard summary={makeSummary({ steps_count: 0 })} detail={detail} />);
    openDetails();
    expect(screen.getByText("暂无过程轨迹")).toBeTruthy();
  });
});
