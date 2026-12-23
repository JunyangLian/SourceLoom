import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type {
  ConversationCitation,
  ConversationMessage,
  ConversationSummary,
  TurnSseEvent,
} from "./types";
import Workspace from "./Workspace";

const mocks = vi.hoisted(() => ({
  libraries: vi.fn(),
  request: vi.fn(),
  requestSseStream: vi.fn(),
}));

vi.mock("../api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api")>();
  return {
    ...actual,
    request: mocks.request,
    requestSseStream: mocks.requestSseStream,
    api: { ...actual.api, libraries: mocks.libraries },
  };
});

function makeRef(id: string, sourceId = "src_b", versionId = "ver_1") {
  return {
    source_id: sourceId,
    location_id: `loc_${id}`,
    asset_id: `ast_${id}`,
    version_id: versionId,
    chunk_id: `chk_${id}`,
    start: 0,
    end: 24,
    normalization: "ws-v1" as const,
    quote_hash: "c".repeat(64),
  };
}

function makeConv(id: string, overrides: Partial<ConversationSummary> = {}): ConversationSummary {
  return {
    conversation_id: id,
    title: `会话 ${id}`,
    pinned: false,
    pinned_at: null,
    linked_task_id: null,
    linked_task: null,
    source_id: null,
    message_count: 0,
    created_at: "2026-12-17T10:00:00+08:00",
    updated_at: "2026-12-17T10:00:00+08:00",
    last_message_at: null,
    ...overrides,
  };
}

function makeAssistantMessage(
  convId: string,
  overrides: Partial<ConversationMessage> = {},
): ConversationMessage {
  const cite: ConversationCitation = {
    n: 1,
    origin: "found",
    source_id: "src_b",
    source_label: "乙库",
    name: "导师意见.md",
    ext: "md",
    page: 1,
    sheet: null,
    excerpt: "作答时间少于30秒样本应予排除（含30秒边界可保留）。",
    state: "current",
    notice: null,
    reason: null,
    also_in: [],
    model_selected: false,
    ref: makeRef("advisor"),
  };
  return {
    message_id: "msg_a1",
    conversation_id: convId,
    seq: 2,
    role: "assistant",
    request_id: "req_1",
    reply_to_message_id: "msg_u1",
    status: "completed",
    mode: "local",
    scope: { source_id: null, source_label: "全部知识库", scope_issue: null },
    content: "已在乙库《导师意见.md》找到排除标准。",
    blocks: [
      {
        kind: "fact",
        label: "原文依据",
        content: "作答时间少于30秒样本应予排除。[1]",
        citations: [1],
      },
      {
        kind: "suggestion",
        label: "整理建议",
        content: "建议优先核对 [1] 乙库《导师意见.md》。",
        citations: [1],
      },
    ],
    gaps: [],
    clarification: null,
    citations: [cite],
    invalidated_citations: [],
    stats: { model_calls: 0, retrieval_calls: 1, elapsed_ms: 12 },
    created_at: "2026-12-17T10:01:00+08:00",
    updated_at: "2026-12-17T10:01:00+08:00",
    ...overrides,
  };
}

beforeEach(() => {
  localStorage.clear();
  mocks.libraries.mockReset().mockResolvedValue({
    items: [
      { library_id: "src_a", name: "甲库" },
      { library_id: "src_b", name: "乙库" },
    ],
  });
  mocks.request.mockReset();
  mocks.requestSseStream.mockReset();
});

describe("Personal Agent Beta 5.1 ConversationPanel", () => {
  it("active=false 时零网络请求；输入框在滚动区外，IME/Shift+Enter 不发送，Enter 发送且用户消息排在回复前", async () => {
    const inactive = render(<Workspace active={false} ready />);
    expect(mocks.request).not.toHaveBeenCalled();
    expect(mocks.libraries).not.toHaveBeenCalled();
    inactive.unmount();

    const turnsSent: string[] = [];
    mocks.request.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.startsWith("/api/personal-agent/conversations") && (!init?.method || init.method === "GET")) {
        return { items: [], total: 0, limit: 50, offset: 0 };
      }
      if (path === "/api/personal-agent/conversations" && init?.method === "POST") {
        return makeConv("conv_1", { title: "星桥研究排除标准" });
      }
      if (path.startsWith("/api/personal-agent/tasks")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      return {};
    });

    mocks.requestSseStream.mockImplementation(
      async (
        _path: string,
        body: { request_id: string; text: string },
        onEvent: (evt: TurnSseEvent) => void,
      ) => {
        turnsSent.push(body.text);
        onEvent({
          seq: 1,
          event: "started",
          conversation_id: "conv_1",
          request_id: body.request_id,
          user_message_id: "msg_u1",
        });
        onEvent({
          seq: 2,
          event: "progress",
          conversation_id: "conv_1",
          request_id: body.request_id,
          stage: "retrieving",
        });
        const assistant = makeAssistantMessage("conv_1", {
          request_id: body.request_id,
          seq: 2,
        });
        onEvent({
          seq: 3,
          event: "done",
          conversation_id: "conv_1",
          request_id: body.request_id,
          message: assistant,
        });
      },
    );

    render(<Workspace active ready />);
    const input = screen.getByLabelText("对话输入框") as HTMLTextAreaElement;
    expect(input.closest(".pa-chat-messages")).toBeNull();

    fireEvent.change(input, { target: { value: "星桥研究" } });
    fireEvent.keyDown(input, { key: "Enter", isComposing: true });
    fireEvent.keyDown(input, { key: "Enter", keyCode: 229 });
    fireEvent.keyDown(input, { key: "Enter", shiftKey: true });
    expect(turnsSent).toEqual([]);

    fireEvent.change(input, { target: { value: "星桥研究\n排除标准是什么？" } });
    fireEvent.keyDown(input, { key: "Enter" });

    await screen.findByText("作答时间少于30秒样本应予排除。[1]");
    expect(turnsSent).toEqual(["星桥研究\n排除标准是什么？"]);
    expect(input.value).toBe("");

    // 用户消息 DOM 顺序必须在助手回复之前
    const userBubble = screen.getByText(/星桥研究\s*排除标准是什么？/);
    const assistantCard = screen.getByLabelText("助手整理结果");
    expect(
      Boolean(userBubble.compareDocumentPosition(assistantCard) & Node.DOCUMENT_POSITION_FOLLOWING),
    ).toBe(true);
  });

  it("支持多会话改名、置顶、搜索、切换草稿隔离、删除与刷新恢复", async () => {
    let convs: ConversationSummary[] = [
      makeConv("conv_old", { title: "旧研究对话", message_count: 2 }),
      makeConv("conv_pin", { title: "置顶目标对话", message_count: 2 }),
    ];

    mocks.request.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.startsWith("/api/personal-agent/tasks")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      if (path.startsWith("/api/personal-agent/conversations?")) {
        const url = new URL("http://localhost" + path);
        const q = url.searchParams.get("q") || "";
        const filtered = q ? convs.filter((c) => c.title.includes(q)) : convs;
        return { items: filtered, total: filtered.length, limit: 50, offset: 0 };
      }
      if (path.startsWith("/api/personal-agent/conversations/") && path.includes("/messages")) {
        const cid = path.split("/")[4];
        return {
          conversation: convs.find((c) => c.conversation_id === cid)!,
          items: [
            {
              ...makeAssistantMessage(cid),
              message_id: `u_${cid}`,
              seq: 1,
              role: "user",
              content: `来自 ${cid} 的消息`,
              blocks: [],
              citations: [],
            },
          ],
          next_cursor: null,
          has_more: false,
        };
      }
      if (path.startsWith("/api/personal-agent/conversations/") && init?.method === "PATCH") {
        const cid = path.split("/")[4];
        const body = JSON.parse(String(init.body)) as { title?: string; pinned?: boolean };
        convs = convs.map((c) =>
          c.conversation_id === cid
            ? {
                ...c,
                title: body.title ?? c.title,
                pinned: body.pinned ?? c.pinned,
                pinned_at: body.pinned ? "2026-12-17T10:10:00+08:00" : null,
              }
            : c,
        );
        return convs.find((c) => c.conversation_id === cid)!;
      }
      if (path.startsWith("/api/personal-agent/conversations/") && init?.method === "DELETE") {
        const cid = path.split("/")[4];
        convs = convs.filter((c) => c.conversation_id !== cid);
        return { conversation_id: cid, deleted: true };
      }
      return {};
    });

    const first = render(<Workspace active ready />);
    await screen.findByText("旧研究对话");

    // 分别在不同会话保留独立草稿
    fireEvent.click(screen.getByRole("button", { name: "打开对话 旧研究对话" }));
    await screen.findByText("来自 conv_old 的消息");
    fireEvent.change(screen.getByLabelText("对话输入框"), { target: { value: "旧会话未发送草稿" } });

    fireEvent.click(screen.getByRole("button", { name: "打开对话 置顶目标对话" }));
    await screen.findByText("来自 conv_pin 的消息");
    expect((screen.getByLabelText("对话输入框") as HTMLTextAreaElement).value).toBe("");
    fireEvent.change(screen.getByLabelText("对话输入框"), { target: { value: "置顶会话草稿" } });

    fireEvent.click(screen.getByRole("button", { name: "打开对话 旧研究对话" }));
    expect((screen.getByLabelText("对话输入框") as HTMLTextAreaElement).value).toBe("旧会话未发送草稿");

    // 改名 & 置顶
    fireEvent.click(screen.getByRole("button", { name: "重命名 置顶目标对话" }));
    fireEvent.change(screen.getByLabelText("重命名对话标题"), { target: { value: "星桥长期对话" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await screen.findByRole("button", { name: "打开对话 星桥长期对话" });

    fireEvent.click(screen.getByRole("button", { name: "置顶 星桥长期对话" }));
    await waitFor(() => {
      const titles = Array.from(document.querySelectorAll(".pa-conv-title")).map((el) => el.textContent);
      expect(titles[0]).toBe("星桥长期对话");
    });

    // 搜索与删除
    fireEvent.change(screen.getByLabelText("搜索对话"), { target: { value: "星桥" } });
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "打开对话 旧研究对话" })).toBeNull();
    });
    fireEvent.change(screen.getByLabelText("搜索对话"), { target: { value: "" } });
    await screen.findByRole("button", { name: "打开对话 旧研究对话" });

    // 两步确认删除
    fireEvent.click(screen.getByRole("button", { name: "删除 旧研究对话" }));
    fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "打开对话 旧研究对话" })).toBeNull();
    });

    // 重新挂载恢复上次会话
    fireEvent.click(screen.getByRole("button", { name: "打开对话 星桥长期对话" }));
    first.unmount();

    render(<Workspace active ready />);
    await screen.findByText("来自 conv_pin 的消息");
  });

  it("流式切换会话时不串屏，点击停止可中断流并调用 cancelTurn", async () => {
    const convs = [
      makeConv("conv_1", { title: "对话一", message_count: 1 }),
      makeConv("conv_2", { title: "对话二", message_count: 1 }),
    ];
    localStorage.setItem("pa_active_conversation_v1", "conv_1");
    let emitToConv1: ((evt: TurnSseEvent) => void) | null = null;
    let resolveConv1Stream: (() => void) | null = null;
    const cancelCalls: string[] = [];

    mocks.request.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.startsWith("/api/personal-agent/tasks")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      if (path.startsWith("/api/personal-agent/conversations?")) {
        return { items: convs, total: 2, limit: 50, offset: 0 };
      }
      if (path.includes("/messages")) {
        const cid = path.split("/")[4];
        return { conversation: convs.find((c) => c.conversation_id === cid)!, items: [], next_cursor: null, has_more: false };
      }
      if (path.includes("/cancel") && init?.method === "POST") {
        cancelCalls.push(path);
        return { conversation_id: "conv_1", request_id: "r1", status: "cancelled", cancel_requested: true };
      }
      return {};
    });

    mocks.requestSseStream.mockImplementation(
      (
        _path: string,
        body: { request_id: string },
        onEvent: (evt: TurnSseEvent) => void,
        signal?: AbortSignal,
      ) =>
        new Promise<void>((resolve, reject) => {
          emitToConv1 = onEvent;
          resolveConv1Stream = resolve;
          onEvent({
            seq: 1,
            event: "started",
            conversation_id: "conv_1",
            request_id: body.request_id,
            user_message_id: "u_stream",
          });
          signal?.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"));
          });
        }),
    );

    render(<Workspace active ready />);
    await screen.findByRole("button", { name: "打开对话 对话一" });

    fireEvent.change(screen.getByLabelText("对话输入框"), { target: { value: "流式长问题" } });
    fireEvent.keyDown(screen.getByLabelText("对话输入框"), { key: "Enter" });
    await screen.findByRole("button", { name: "停止生成" });

    // 切到对话二后，对话一迟到的 block 事件绝不能显示在对话二画面中
    fireEvent.click(screen.getByRole("button", { name: "打开对话 对话二" }));
    await act(async () => {
      emitToConv1?.({
        seq: 2,
        event: "block",
        conversation_id: "conv_1",
        request_id: "any",
        index: 0,
        block: { kind: "fact", label: "原文依据", content: "SECRET_FROM_CONV1", citations: [] },
      });
    });
    expect(screen.queryByText("SECRET_FROM_CONV1")).toBeNull();

    // 切回对话一并点击“停止”
    fireEvent.click(screen.getByRole("button", { name: "打开对话 对话一" }));
    await screen.findByText("SECRET_FROM_CONV1");
    fireEvent.click(screen.getByRole("button", { name: "停止生成" }));

    await waitFor(() => {
      expect(cancelCalls.length).toBe(1);
    });
    await act(async () => {
      resolveConv1Stream?.();
    });
  });

  it("点击原文先实时核验，有效打开预览，失效显示“来源已变化，重新查找”并清空模型缺口", async () => {
    const conv = makeConv("conv_v", { title: "核验会话", message_count: 2 });
    localStorage.setItem("pa_active_conversation_v1", "conv_v");

    let reviewMode: "current" | "changed" = "current";
    mocks.request.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.startsWith("/api/personal-agent/tasks")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      if (path.startsWith("/api/personal-agent/conversations?")) {
        return { items: [conv], total: 1, limit: 50, offset: 0 };
      }
      if (path.includes("/citations/1/review") && init?.method === "POST") {
        if (reviewMode === "current") {
          return {
            checked_at: "2026-12-17T10:05:00+08:00",
            state: "current",
            reason: null,
            notice: null,
            name: "导师意见.md",
            current_name: "导师意见.md",
            ext: "md",
            path: "D:/safe/导师意见.md",
            page: 1,
            sheet: null,
            snippet: "作答时间少于30秒样本应予排除（含30秒边界可保留）。",
            ref: makeRef("advisor"),
          };
        }
        return {
          checked_at: "2026-12-17T10:06:00+08:00",
          state: "unavailable",
          reason: "unselected",
          notice: "来源已变化，重新查找",
          name: "导师意见.md",
          current_name: null,
          ext: "md",
          path: null,
          snippet: null,
          ref: makeRef("advisor"),
        };
      }
      if (path.includes("/messages")) {
        return {
          conversation: conv,
          items: [
            {
              ...makeAssistantMessage("conv_v"),
              message_id: "u1",
              seq: 1,
              role: "user",
              content: "查排除规则",
              blocks: [],
              citations: [],
            },
            makeAssistantMessage("conv_v", {
              mode: "assisted",
              gaps: ["尚需核实第二轮问卷是否改版"],
            }),
          ],
          next_cursor: null,
          has_more: false,
        };
      }
      return {};
    });

    render(<Workspace active ready />);
    await screen.findByText("导师意见.md");
    expect(screen.getByText(/尚需核实第二轮问卷是否改版/)).toBeTruthy();

    // 1. 当前有效 -> 打开文档预览弹窗
    fireEvent.click(screen.getByRole("button", { name: "查看原文" }));
    await screen.findByRole("dialog", { name: "导师意见.md 的预览" });
    fireEvent.click(screen.getByRole("button", { name: "关闭" }));

    // 2. 资料撤出后再次点击 -> 拦截弹窗、撤销模型建议与模型缺口、提示重新查找
    reviewMode = "changed";
    fireEvent.click(screen.getByRole("button", { name: "查看原文" }));
    await screen.findByText(/来源已变化，已停止打开旧摘录/);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getAllByText(/来源已变化，重新查找/).length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText(/建议优先核对/)).toBeNull();
    expect(screen.queryByText(/尚需核实第二轮问卷是否改版/)).toBeNull();
    expect(screen.getByRole("button", { name: "重新查找" })).toBeTruthy();
  });

  it("长对话上翻保留位置并显示回到底部入口", async () => {
    const conv = makeConv("conv_scroll", { title: "长对话", message_count: 1 });
    localStorage.setItem("pa_active_conversation_v1", "conv_scroll");

    mocks.request.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/personal-agent/tasks")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      if (path.startsWith("/api/personal-agent/conversations?")) {
        return { items: [conv], total: 1, limit: 50, offset: 0 };
      }
      if (path.includes("/messages")) {
        return {
          conversation: conv,
          items: [makeAssistantMessage("conv_scroll")],
          next_cursor: null,
          has_more: false,
        };
      }
      return {};
    });

    render(<Workspace active ready />);
    const log = await screen.findByRole("log", { name: "对话消息记录" });
    Object.defineProperty(log, "scrollHeight", { value: 1200, configurable: true });
    Object.defineProperty(log, "clientHeight", { value: 400, configurable: true });
    log.scrollTop = 100;
    fireEvent.scroll(log);

    const btn = await screen.findByRole("button", { name: "回到底部" });
    fireEvent.click(btn);
    expect(log.scrollTop).toBe(1200);
    expect(screen.queryByRole("button", { name: "回到底部" })).toBeNull();
  });

  it("回答底栏展示单轮调用次数、Token 与分模型费用明细", async () => {
    const conv = makeConv("conv_usage", { title: "费用会话", message_count: 2 });
    localStorage.setItem("pa_active_conversation_v1", "conv_usage");

    mocks.request.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/personal-agent/tasks")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      if (path.startsWith("/api/personal-agent/conversations?")) {
        return { items: [conv], total: 1, limit: 50, offset: 0 };
      }
      if (path.includes("/messages")) {
        return {
          conversation: conv,
          items: [
            makeAssistantMessage("conv_usage", {
              mode: "assisted",
              usage_summary: {
                calls: 2,
                input_tokens: 1840,
                output_tokens: 410,
                estimated_cost: 0.0023,
                models_used: ["deepseek-chat", "kimi-k3.2-flash"],
                by_model: [
                  {
                    model: "kimi-k3.2-flash",
                    tier: "fast",
                    calls: 1,
                    input_tokens: 620,
                    output_tokens: 90,
                    estimated_cost: 0.0002,
                  },
                  {
                    model: "deepseek-chat",
                    tier: "main",
                    calls: 1,
                    input_tokens: 1220,
                    output_tokens: 320,
                    estimated_cost: 0.0021,
                  },
                ],
              },
            }),
          ],
          next_cursor: null,
          has_more: false,
        };
      }
      return {};
    });

    render(<Workspace active ready />);
    const summaryLine = await screen.findByText(/2 次调用 · 2,250 tokens · ≈¥0.0023/);
    fireEvent.click(summaryLine);
    expect(await screen.findByText(/快速 · kimi-k3\.2-flash/)).toBeTruthy();
    expect(screen.getByText(/主模型 · deepseek-chat/)).toBeTruthy();
  });

  it("回答顶部展示过程工作单摘要，点击正文 [E1] 触发实时核验并带偏移打开原文", async () => {
    const conv = makeConv("conv_trace", { title: "轨迹会话", message_count: 2 });
    localStorage.setItem("pa_active_conversation_v1", "conv_trace");
    const reviewed: string[] = [];

    mocks.request.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.startsWith("/api/personal-agent/tasks")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      if (path.startsWith("/api/personal-agent/conversations?")) {
        return { items: [conv], total: 1, limit: 50, offset: 0 };
      }
      if (path.includes("/citations/1/review") && init?.method === "POST") {
        reviewed.push(path);
        return {
          checked_at: "2026-12-23T10:05:00+08:00",
          state: "current",
          reason: null,
          notice: null,
          name: "正式通知.md",
          current_name: "正式通知.md",
          ext: "md",
          path: "D:/safe/正式通知.md",
          page: 1,
          sheet: null,
          snippet: "验收前不得支付任何预付款项",
          ref: makeRef("formal"),
        };
      }
      if (path.includes("/messages")) {
        return {
          conversation: conv,
          items: [
            makeAssistantMessage("conv_trace", {
              mode: "assisted",
              content: "先验收再付款。[E1]",
              blocks: [
                { kind: "fact", label: "原文依据", content: "先验收再付款。[E1]", citations: [1] },
              ],
              trace_summary: {
                trace_id: "trace_1",
                execution_mode: "direct",
                doc_count: 1,
                steps_count: 2,
                excluded_count: 0,
                excluded_draft_count: 0,
                memory_recalled_count: 0,
                memory_used_count: 0,
                verified_passed: 1,
                verified_blocked: 0,
                verified_total: 1,
                has_blocked: false,
              },
            }),
          ],
          next_cursor: null,
          has_more: false,
        };
      }
      return {};
    });

    render(<Workspace active ready />);
    expect(await screen.findByText(/检索 1 份文档 · 排除 0 份 · 采纳 0 条记忆 · 核验 1\/1 通过/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "跳转到原文引用 [E1]" }));
    await screen.findByRole("dialog", { name: "正式通知.md 的预览" });
    expect(reviewed.length).toBe(1);
    expect(await screen.findByText("命中原文 · 第 1 页")).toBeTruthy();
    expect(screen.getByText("验收前不得支付任何预付款项")).toBeTruthy();
  });
});
