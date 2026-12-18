import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ConversationPanel from "./ConversationPanel";
import FollowupEditor from "./FollowupEditor";
import FollowupsPanel from "./FollowupsPanel";
import type {
  ConversationMessage,
  ConversationSummary,
  FollowupCard,
  FollowupDetail,
  FollowupEvidence,
  FollowupFinding,
  FollowupOverviewResponse,
} from "./types";

const mocks = vi.hoisted(() => ({
  overview: vi.fn(),
  verify: vi.fn(),
  feedback: vi.fn(),
  seen: vi.fn(),
  retry: vi.fn(),
  action: vi.fn(),
  cancel: vi.fn(),
  settings: vi.fn(),
  suggest: vi.fn(),
  create: vi.fn(),
  listConversations: vi.fn(),
  listMessages: vi.fn(),
  createConversation: vi.fn(),
  updateConversation: vi.fn(),
  previewDeleteConversation: vi.fn(),
  deleteConversation: vi.fn(),
  streamTurn: vi.fn(),
  cancelTurn: vi.fn(),
  reviewCitation: vi.fn(),
}));

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return {
    ...actual,
    paApi: {
      ...actual.paApi,
      listFollowupsOverview: mocks.overview,
      verifyFindingEvidence: mocks.verify,
      feedbackFinding: mocks.feedback,
      markFollowupSeen: mocks.seen,
      retryFinding: mocks.retry,
      followupAction: mocks.action,
      cancelFollowup: mocks.cancel,
      setFollowupsEnabled: mocks.settings,
      suggestFollowup: mocks.suggest,
      createFollowup: mocks.create,
      listConversations: mocks.listConversations,
      listMessages: mocks.listMessages,
      createConversation: mocks.createConversation,
      updateConversation: mocks.updateConversation,
      previewDeleteConversation: mocks.previewDeleteConversation,
      deleteConversation: mocks.deleteConversation,
      streamTurn: mocks.streamTurn,
      cancelTurn: mocks.cancelTurn,
      reviewCitation: mocks.reviewCitation,
    },
  };
});

function makeRef(id = "adv") {
  return {
    source_id: "src_b",
    location_id: `loc_${id}`,
    asset_id: `ast_${id}`,
    version_id: "ver_1",
    chunk_id: `chk_${id}`,
    start: 0,
    end: 20,
    normalization: "ws-v1" as const,
    quote_hash: "a".repeat(64),
  };
}

function makeFinding(overrides: Partial<FollowupFinding> = {}): FollowupFinding {
  const finding_id = overrides.finding_id ?? "pf_1";
  const ev: FollowupEvidence = {
    ref: makeRef(),
    doc_name: "导师意见.md",
    excerpt: "剔除作答时间不足 30 秒的样本。",
    page: 2,
    sheet: null,
    heading: "组会纪要",
    snippet: "剔除作答时间不足 30 秒的样本。",
    finding_id,
    evidence_index: 0,
  };
  return {
    finding_id,
    followup_id: "fu_1",
    state: "ready",
    prev_state: null,
    silence_reason: null,
    summary: "《导师意见.md》第 2 页写到“剔除作答时间不足 30 秒的样本”。可直接打开原文核对。",
    evidence: [ev],
    pending: [],
    blockers: [],
    provisional: false,
    model: {},
    depends: {},
    version_id: "ver_1",
    observed_at: "2026-12-17T10:00:00+08:00",
    feedback: null,
    review_state: "done",
    review_attempts: 0,
    review_error: null,
    review_next_at: null,
    pending_reason: null,
    can_retry: false,
    seen_at: "2026-12-17T10:02:00+08:00",
    created_at: "2026-12-17T10:00:00+08:00",
    updated_at: "2026-12-17T10:00:00+08:00",
    ...overrides,
  };
}

function makeCard(overrides: Partial<FollowupCard> = {}): FollowupCard {
  const primary = overrides.primary !== undefined ? overrides.primary : makeFinding();
  return {
    followup_id: "fu_1",
    title: "星桥问卷 · 第一轮样本排除标准",
    subject: "星桥",
    qualifiers: ["第一轮", "样本排除标准"],
    gap_text: "星桥研究第一轮的样本排除标准",
    question_text: "星桥研究第一轮的样本排除标准",
    origin_kind: "conversation_gap",
    status: "resolved",
    card_state: "found",
    status_label: "已找到",
    stopped_reason: "evidence_found",
    stopped_reason_label: "已找到满足条件的依据，跟进自动结束。",
    conversation_id: "conv_1",
    message_id: "msg_a1",
    task_id: null,
    conversation_title: "研究方法",
    due_at: null,
    completion: { once: true },
    scope_type: "all",
    scope_source_id: null,
    unread_count: 1,
    had_wrong_link: false,
    pending_reason: null,
    can_retry: false,
    retry_finding_id: null,
    background_work: false,
    primary,
    others: [],
    findings_total: 1,
    created_at: "2026-12-17T10:00:00+08:00",
    updated_at: "2026-12-17T10:00:00+08:00",
    resolved_at: "2026-12-17T10:00:00+08:00",
    ...overrides,
  };
}

function makeOverview(items: FollowupCard[], overrides: Partial<FollowupOverviewResponse> = {}): FollowupOverviewResponse {
  const unread = items.reduce((acc, c) => acc + c.unread_count, 0);
  return {
    items,
    total: items.length,
    limit: 10,
    next_cursor: null,
    unread_total: unread,
    counts: {
      total: items.length,
      unread,
      new: items.filter((c) => c.unread_count > 0).length,
      active: items.filter((c) => c.status === "active").length,
      paused: items.filter((c) => c.status === "paused").length,
      ended: items.filter((c) => ["resolved", "cancelled", "expired"].includes(c.status)).length,
    },
    state: { enabled: true, baseline_at: null, paused_at: null, last_run_at: null, last_error: null },
    checked_at: "2026-12-17T10:05:00+08:00",
    ...overrides,
  };
}

function makeDetail(overrides: Partial<FollowupDetail> = {}): FollowupDetail {
  return {
    followup_id: "fu_new",
    conversation_id: "conv_1",
    message_id: "msg_a1",
    task_id: null,
    gap_text: "星桥研究第一轮的样本排除标准",
    question_text: "星桥研究第一轮的样本排除标准",
    subject: "星桥",
    qualifiers: ["第一轮", "样本"],
    status: "resolved",
    stopped_reason: "evidence_found",
    completion: { once: true, type: "evidence_found" },
    depends: {},
    revision: 1,
    findings: [makeFinding({ finding_id: "pf_new" })],
    created_at: "2026-12-17T10:00:00+08:00",
    updated_at: "2026-12-17T10:00:00+08:00",
    ...overrides,
  };
}

beforeEach(() => {
  localStorage.clear();
  Object.values(mocks).forEach((fn) => fn.mockReset());
  mocks.overview.mockResolvedValue(makeOverview([makeCard()]));
  mocks.suggest.mockResolvedValue({ text: "星桥研究第一轮的样本排除标准", subject: "星桥", qualifiers: ["第一轮", "样本", "排除"], example: "" });
  mocks.seen.mockResolvedValue({ followup_id: "fu_1", marked: 1, unread_count: 0 });
  mocks.feedback.mockResolvedValue({ finding_id: "pf_1", state: "dismissed" });
  mocks.settings.mockResolvedValue({ enabled: false, paused_at: null });
  mocks.retry.mockResolvedValue({ finding_id: "pf_1", state: "candidate", review_state: "pending", pending_reason: "排队中" });
  mocks.action.mockResolvedValue({});
  mocks.cancel.mockResolvedValue({});
});

describe("Beta 5.4B FollowupsPanel", () => {
  it("展示聚合卡片：查看原文先核验再打开、看过清除未读、关联错了等待服务端并刷新状态", async () => {
    let cards = [makeCard()];
    mocks.overview.mockImplementation(async () => makeOverview(cards));
    mocks.verify.mockResolvedValue({
      checked_at: "2026-12-17T10:06:00+08:00",
      finding_id: "pf_1",
      evidence_index: 0,
      state: "current",
      reason: null,
      notice: null,
      name: "导师意见.md",
      current_name: "导师意见.md",
      ext: "md",
      path: "D:/lib/导师意见.md",
      page: 2,
      sheet: null,
      snippet: "剔除作答时间不足 30 秒的样本。",
      ref: makeRef(),
      finding_state: "ready",
      followup_status: "resolved",
    });
    const preview = vi.fn();
    const ret = vi.fn();
    render(<FollowupsPanel active ready onOpenPreview={preview} onReturnToConversation={ret} />);
    expect(await screen.findByText("星桥问卷 · 第一轮样本排除标准")).toBeTruthy();
    expect(screen.getByText("新发现")).toBeTruthy();
    expect(screen.getByText("已找到")).toBeTruthy();
    expect(screen.getByText(/来自你在「研究方法」对话中提出的问题/)).toBeTruthy();

    fireEvent.click(screen.getByText("查看原文"));
    await waitFor(() => expect(preview).toHaveBeenCalled());
    expect(mocks.verify).toHaveBeenCalledWith("pf_1", 0);
    expect(preview.mock.calls[0][0]).toMatchObject({
      locationId: "loc_adv",
      path: "D:/lib/导师意见.md",
      focus: { page: 2, snippet: "剔除作答时间不足 30 秒的样本。" },
    });

    // 看过：服务端确认后再刷新，未读清零但不改变跟进状态
    cards = [makeCard({ unread_count: 0 })];
    fireEvent.click(screen.getByText("看过"));
    await waitFor(() => expect(mocks.seen).toHaveBeenCalledWith("fu_1"));
    await waitFor(() => expect(screen.queryByText("新发现")).toBeNull());
    expect(screen.getByText("已找到")).toBeTruthy();

    // 关联错了：等待服务端结果后按恢复后的实际状态展示
    cards = [
      makeCard({
        unread_count: 0,
        status: "active",
        card_state: "following",
        status_label: "已继续跟进",
        stopped_reason: null,
        stopped_reason_label: null,
        had_wrong_link: true,
        primary: null,
        findings_total: 0,
        resolved_at: null,
      }),
    ];
    fireEvent.click(screen.getByText("关联错了"));
    await waitFor(() => expect(mocks.feedback).toHaveBeenCalledWith("pf_1", "wrong_link"));
    expect(await screen.findByText("已继续跟进")).toBeTruthy();
    expect(screen.getByText("已纠正错误关联，已继续跟进。")).toBeTruthy();

    // 回到原对话带来源会话与消息
    fireEvent.click(screen.getByText("回到原对话"));
    expect(ret).toHaveBeenCalledWith("conv_1", "msg_a1");
  });

  it("暂定发现先写清还缺什么再展开参考资料；失效核验移除摘录；重试核实与后台开关可用", async () => {
    const provisional = makeCard({
      followup_id: "fu_quote",
      title: "工作站采购 · 报价 金额 有效期",
      status: "active",
      card_state: "following",
      status_label: "仍在跟进",
      stopped_reason: null,
      stopped_reason_label: null,
      unread_count: 0,
      conversation_id: null,
      conversation_title: null,
      gap_text: "工作站采购需要有效报价，包含金额和有效期",
      primary: makeFinding({
        finding_id: "pf_quote",
        summary: "《旧报价.md》第 1 页写到“报价 3 万元，有效期至 2026-01-01”。原文有效期已过期，仍缺有效依据。",
        provisional: true,
        blockers: ["expired_quote"],
        pending: ["原文有效期至 2026-01-01，已过期；原决定保留，仍缺有效依据。"],
        evidence: [
          {
            ref: makeRef("old"),
            doc_name: "旧报价.md",
            excerpt: "报价 3 万元，有效期至 2026-01-01。",
            page: 1,
            sheet: null,
            heading: "",
            snippet: "报价 3 万元，有效期至 2026-01-01。",
            finding_id: "pf_quote",
            evidence_index: 0,
          },
        ],
      }),
    });
    const retryCard = makeCard({
      followup_id: "fu_retry",
      title: "星桥问卷 · 待核实事项",
      status: "active",
      card_state: "unverified",
      status_label: "待核实",
      stopped_reason: null,
      stopped_reason_label: null,
      unread_count: 0,
      primary: null,
      findings_total: 0,
      pending_reason: "模型复核未完成，近似材料保留待核实，可稍后重试。",
      can_retry: true,
      retry_finding_id: "pf_retry",
      conversation_title: null,
      gap_text: "星桥问卷的样本排除标准",
    });
    let cards = [provisional, retryCard];
    mocks.overview.mockImplementation(async () => makeOverview(cards));
    mocks.verify.mockResolvedValue({
      checked_at: "2026-12-17T10:06:00+08:00",
      finding_id: "pf_quote",
      evidence_index: 0,
      state: "unavailable",
      reason: "evidence_unavailable",
      notice: "原依据已不可用（原件撤出、替换或引用失效）。",
      name: "旧报价.md",
      current_name: null,
      path: null,
      snippet: null,
      ref: makeRef("old"),
      finding_state: "invalidated",
      followup_status: "active",
    });
    const preview = vi.fn();
    render(<FollowupsPanel active ready onOpenPreview={preview} onReturnToConversation={vi.fn()} />);
    expect(await screen.findByText("还缺什么：")).toBeTruthy();
    expect(screen.getByText(/原文有效期至 2026-01-01，已过期/)).toBeTruthy();
    // 参考资料默认折叠，展开后可见摘录与查看原文
    const refsSummary = screen.getByText("参考资料（1）");
    expect(screen.getByText("旧报价.md")).toBeTruthy();
    fireEvent.click(refsSummary);
    const verifyButtons = screen.getAllByText("查看原文");
    cards = [makeCard({ ...provisional, primary: null, findings_total: 0 }), retryCard];
    fireEvent.click(verifyButtons[0]);
    await waitFor(() => expect(mocks.verify).toHaveBeenCalledWith("pf_quote", 0));
    expect(preview).not.toHaveBeenCalled();
    expect(await screen.findByText("原依据已不可用（原件撤出、替换或引用失效）。")).toBeTruthy();
    await waitFor(() => expect(screen.queryByText("旧报价.md")).toBeNull());

    // 重试核实
    fireEvent.click(screen.getByText("重试核实"));
    await waitFor(() => expect(mocks.retry).toHaveBeenCalledWith("pf_retry"));
    expect(await screen.findByText("已重新排队核实，后台会继续复核。")).toBeTruthy();
  });

  it("旧 UI 迟到响应不打开已失效卡片；分页加载；后台开关与生命周期操作", async () => {
    const card1 = makeCard({ followup_id: "fu_a", title: "跟进 A", unread_count: 0 });
    const card2 = makeCard({
      followup_id: "fu_b",
      title: "跟进 B",
      status: "active",
      card_state: "found",
      status_label: "已找到",
      stopped_reason: null,
      stopped_reason_label: null,
      unread_count: 0,
      completion: { once: false },
    });
    let page2Items = [card2];
    mocks.overview.mockImplementation(async (params?: { cursor?: string }) => {
      if (params?.cursor === "cur_1") return makeOverview(page2Items, { next_cursor: null });
      return makeOverview([card1], { next_cursor: "cur_1", total: 2 });
    });
    let resolveVerify: (value: unknown) => void = () => {};
    const verifyPromise = new Promise((resolve) => {
      resolveVerify = resolve;
    });
    mocks.verify.mockReturnValue(verifyPromise);
    const preview = vi.fn();
    const firstView = render(<FollowupsPanel active ready onOpenPreview={preview} onReturnToConversation={vi.fn()} />);
    expect(await screen.findByText("跟进 A")).toBeTruthy();
    expect(screen.queryByText("跟进 B")).toBeNull();
    fireEvent.click(screen.getByText("加载更多"));
    expect(await screen.findByText("跟进 B")).toBeTruthy();
    expect(mocks.overview).toHaveBeenCalledWith({ cursor: "cur_1", limit: 10 });

    // 点击查看原文后卡片被刷新移除，迟到的 current 响应不得打开旧原文
    fireEvent.click(screen.getAllByText("查看原文")[0]);
    page2Items = [];
    mocks.overview.mockImplementation(async () => makeOverview([], { next_cursor: null, total: 0 }));
    fireEvent.click(screen.getByText("刷新"));
    await waitFor(() => expect(screen.queryByText("跟进 A")).toBeNull());
    await act(async () => {
      resolveVerify({
        checked_at: "2026-12-17T10:06:00+08:00",
        finding_id: "pf_1",
        evidence_index: 0,
        state: "current",
        reason: null,
        notice: null,
        name: "导师意见.md",
        current_name: "导师意见.md",
        ext: "md",
        path: "D:/lib/导师意见.md",
        page: 2,
        sheet: null,
        snippet: "剔除作答时间不足 30 秒的样本。",
        ref: makeRef(),
        finding_state: "ready",
        followup_status: "resolved",
      });
    });
    await waitFor(() => expect(preview).not.toHaveBeenCalled());
    firstView.unmount();

    // 后台开关与生命周期（使用新渲染的列表）
    mocks.overview.mockImplementation(async () => makeOverview([card2]));
    const view = render(<FollowupsPanel active ready onOpenPreview={preview} onReturnToConversation={vi.fn()} />);
    expect(await screen.findByText("跟进 B")).toBeTruthy();
    mocks.settings.mockResolvedValue({ enabled: false, paused_at: null });
    mocks.overview.mockImplementation(async () =>
      makeOverview([card2], {
        state: { enabled: false, baseline_at: null, paused_at: "2026-12-17T10:00:00+08:00", last_run_at: null, last_error: null },
      }),
    );
    fireEvent.click(screen.getByText("暂停后台跟进"));
    await waitFor(() => expect(mocks.settings).toHaveBeenCalledWith(false));
    expect(await screen.findByText(/后台跟进已暂停：不会自动检查新材料/)).toBeTruthy();

    fireEvent.click(screen.getByText("暂停"));
    await waitFor(() => expect(mocks.action).toHaveBeenCalledWith("fu_b", "pause"));
    fireEvent.click(screen.getByText("取消跟进"));
    await waitFor(() => expect(mocks.cancel).toHaveBeenCalledWith("fu_b"));
    view.unmount();
  });
});

describe("Beta 5.4B FollowupEditor", () => {
  it("自动建议对象与条件；失败保留编辑内容并用同一幂等键重试；修改条件后更换幂等键；双击只提交一次", async () => {
    const saved = vi.fn();
    render(<FollowupEditor initialText="星桥研究第一轮的样本排除标准" onCancel={vi.fn()} onSaved={saved} />);
    const subjectInput = screen.getByLabelText("等待对象") as HTMLInputElement;
    const qualifiersInput = screen.getByLabelText("限定条件") as HTMLInputElement;
    await waitFor(() => expect(subjectInput.value).toBe("星桥"));
    await waitFor(() => expect(qualifiersInput.value).toContain("第一轮"));
    expect(subjectInput.value).toBe("星桥");

    // 首次保存失败：保留输入与同一幂等键
    let rejectFirst: (err: Error) => void = () => {};
    mocks.create.mockImplementationOnce(
      () =>
        new Promise((_, reject) => {
          rejectFirst = reject;
        }),
    );
    const submit = screen.getByText("保存并开始留意");
    fireEvent.click(submit);
    fireEvent.click(submit);
    expect(mocks.create).toHaveBeenCalledTimes(1);
    const firstPayload = mocks.create.mock.calls[0][0];
    expect(firstPayload).toMatchObject({
      gap_text: "星桥研究第一轮的样本排除标准",
      subject: "星桥",
      completion: { once: true },
      scope_type: "all",
    });
    expect(firstPayload.qualifiers).toContain("第一轮");
    await act(async () => {
      rejectFirst(new Error("temporary failure"));
    });
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect((screen.getByLabelText("等什么") as HTMLTextAreaElement).value).toBe("星桥研究第一轮的样本排除标准");
    expect(subjectInput.value).toBe("星桥");

    mocks.create.mockResolvedValueOnce(makeDetail());
    fireEvent.click(screen.getByText("保存并开始留意"));
    await waitFor(() => expect(saved).toHaveBeenCalled());
    expect(mocks.create.mock.calls[1][0].idempotency_key).toBe(firstPayload.idempotency_key);

    // 修改条件后幂等键变化，不会悄悄复用旧跟进
    const gap = screen.getByLabelText("等什么") as HTMLTextAreaElement;
    fireEvent.change(gap, { target: { value: "星桥研究第一轮样本排除标准（改）" } });
    mocks.create.mockResolvedValueOnce(makeDetail());
    fireEvent.click(screen.getByText("保存并开始留意"));
    await waitFor(() => expect(mocks.create).toHaveBeenCalledTimes(3));
    expect(mocks.create.mock.calls[2][0].idempotency_key).not.toBe(firstPayload.idempotency_key);
  });
});

describe("Beta 5.4B 对话内建立跟进与回到原对话", () => {
  function makeConv(): ConversationSummary {
    return {
      conversation_id: "conv_1",
      title: "研究方法",
      pinned: false,
      pinned_at: null,
      linked_task_id: null,
      linked_task: null,
      source_id: null,
      message_count: 2,
      created_at: "2026-12-17T10:00:00+08:00",
      updated_at: "2026-12-17T10:00:00+08:00",
      last_message_at: "2026-12-17T10:01:00+08:00",
    };
  }
  function messages(): ConversationMessage[] {
    return [
      {
        message_id: "msg_u1",
        conversation_id: "conv_1",
        seq: 1,
        role: "user",
        request_id: "req_1",
        reply_to_message_id: null,
        status: "completed",
        mode: "local",
        scope: { source_id: null, source_label: "全部知识库" },
        content: "星桥研究第一轮的样本排除标准是什么？",
        blocks: [],
        gaps: [],
        clarification: null,
        citations: [],
        invalidated_citations: [],
        stats: { model_calls: 0, retrieval_calls: 0, elapsed_ms: 0 },
        created_at: "2026-12-17T10:00:00+08:00",
        updated_at: "2026-12-17T10:00:00+08:00",
      },
      {
        message_id: "msg_a1",
        conversation_id: "conv_1",
        seq: 2,
        role: "assistant",
        request_id: "req_1",
        reply_to_message_id: "msg_u1",
        status: "completed",
        mode: "local",
        scope: { source_id: null, source_label: "全部知识库" },
        content: "当前全部可用知识库中暂未查到直接匹配的现行原文片段，可换个关键词重试。",
        blocks: [{ kind: "notice", label: "未查到现行原文", content: "当前全部可用知识库中暂未查到直接匹配的现行原文片段，可换个关键词重试。", citations: [] }],
        gaps: ["在限定范围“甲库”内未找到与本轮问题直接匹配的现行有效依据。"],
        clarification: null,
        citations: [],
        invalidated_citations: [],
        stats: { model_calls: 0, retrieval_calls: 1, elapsed_ms: 10 },
        created_at: "2026-12-17T10:01:00+08:00",
        updated_at: "2026-12-17T10:01:00+08:00",
      },
    ];
  }

  it("从缺口点帮我留意建立跟进（不新增伪造用户消息），即时展示结果，侧栏跟进徽标与回到原对话高亮", async () => {
    localStorage.setItem("pa_active_conversation_v1", "conv_1");
    mocks.listConversations.mockResolvedValue({ items: [makeConv()], total: 1, limit: 50, offset: 0 });
    mocks.listMessages.mockResolvedValue({ conversation: makeConv(), items: messages(), next_cursor: null, has_more: false });
    let unread = 0;
    let noticeMode: "found" | "lost" = "found";
    const overviewCard = makeCard({
      followup_id: "fu_new",
      conversation_id: "conv_1",
      message_id: "msg_a1",
      unread_count: 1,
      status: "resolved",
      card_state: "found",
      status_label: "已找到",
    });
    const lostCard = makeCard({
      followup_id: "fu_new",
      conversation_id: "conv_1",
      message_id: "msg_a1",
      unread_count: 0,
      status: "resolved",
      card_state: "resolved",
      status_label: "原依据已失效",
      stopped_reason: "evidence_found",
      stopped_reason_label: "此前找到的原文已变化，需重新核对。",
      primary: null,
      findings_total: 0,
      can_reopen: true,
    });
    mocks.overview.mockImplementation(async (params?: { followup_id?: string; limit?: number }) => {
      if (params?.followup_id === "fu_new") {
        return makeOverview([noticeMode === "lost" ? lostCard : overviewCard]);
      }
      return unread > 0 ? makeOverview([overviewCard]) : makeOverview([], { unread_total: 0 });
    });
    mocks.create.mockResolvedValueOnce(makeDetail());
    const preview = vi.fn();
    render(
      <ConversationPanel
        active
        ready
        hidden={false}
        pickerOpen={false}
        libraries={[]}
        recentTasks={[]}
        onOpenTask={vi.fn()}
        onOpenPreview={preview}
      />,
    );
    expect(await screen.findByLabelText("助手整理结果")).toBeTruthy();
    // 草稿保留
    const input = screen.getByLabelText("对话输入框") as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: "我的线程草稿" } });

    // 展开缺口并点帮我留意
    fireEvent.click(screen.getByText(/缺口与待核对提示（1）/));
    fireEvent.click(screen.getByText("帮我留意"));
    const gapInput = (await screen.findByLabelText("等什么")) as HTMLTextAreaElement;
    expect(gapInput.value).toContain("甲库");
    fireEvent.change(gapInput, { target: { value: "星桥研究第一轮的样本排除标准" } });
    await waitFor(() => expect((screen.getByLabelText("等待对象") as HTMLInputElement).value).toBe("星桥"));
    fireEvent.click(screen.getByText("保存并开始留意"));
    await waitFor(() => expect(mocks.create).toHaveBeenCalled());
    expect(mocks.create.mock.calls[0][0]).toMatchObject({
      conversation_id: "conv_1",
      message_id: "msg_a1",
      gap_text: "星桥研究第一轮的样本排除标准",
      subject: "星桥",
    });
    // 不新增伪造的用户聊天消息，也不触发一轮新回答
    expect(mocks.streamTurn).not.toHaveBeenCalled();
    expect(await screen.findByText("已建立跟进")).toBeTruthy();
    expect(await screen.findByText(/已找到：《导师意见\.md》第 2 页/)).toBeTruthy();
    expect(input.value).toBe("我的线程草稿");

    // 原件改版/撤出后，原对话中的过时摘要被最新概览替换
    noticeMode = "lost";
    fireEvent(window, new Event("focus"));
    expect(await screen.findByText("此前找到的原文已变化，需重新核对。")).toBeTruthy();
    await waitFor(() => expect(screen.queryByText(/已找到：《导师意见\.md》第 2 页/)).toBeNull());
    noticeMode = "found";

    // 侧栏跟进入口：按未读目标数显示“有更新的跟进”
    unread = 1;
    const followupEntry = screen.getByLabelText("跟进");
    fireEvent.click(followupEntry);
    expect(await screen.findByRole("region", { name: "跟进" })).toBeTruthy();
    expect(await screen.findByText("星桥问卷 · 第一轮样本排除标准")).toBeTruthy();
    expect(screen.getAllByText("1 条有更新的跟进").length).toBeGreaterThanOrEqual(1);

    // 回到原对话：保留草稿并高亮对应历史消息
    fireEvent.click(screen.getByText("回到原对话"));
    await waitFor(() => expect(screen.getByLabelText("对话输入框")).toBeTruthy());
    await waitFor(() => expect(screen.getByLabelText("助手整理结果").className).toContain("is-highlighted"));
    expect((screen.getByLabelText("对话输入框") as HTMLTextAreaElement).value).toBe("我的线程草稿");
  });

  it("删除对话预览列出受影响的跟进", async () => {
    mocks.listConversations.mockResolvedValue({ items: [makeConv()], total: 1, limit: 50, offset: 0 });
    mocks.listMessages.mockResolvedValue({ conversation: makeConv(), items: messages(), next_cursor: null, has_more: false });
    mocks.previewDeleteConversation.mockResolvedValue({
      conversation_id: "conv_1",
      derived_auto_count: 0,
      standalone_user_count: 0,
      derived_auto: [],
      standalone_user: [],
      followups: { total: 2, active: 1 },
    });
    render(
      <ConversationPanel
        active
        ready
        hidden={false}
        pickerOpen={false}
        libraries={[]}
        recentTasks={[]}
        onOpenTask={vi.fn()}
        onOpenPreview={vi.fn()}
      />,
    );
    expect(await screen.findAllByLabelText("删除 研究方法")).toBeTruthy();
    fireEvent.click(screen.getAllByLabelText("删除 研究方法")[0]);
    expect(await screen.findByText(/关联跟进：2 项（1 项进行中）将随对话删除/)).toBeTruthy();
  });
});

describe("Beta 5.4B 评审修正：计数同步、卡片精简与原依据失效", () => {
  it("页头与父级按未读目标数 counts.new 同步；分页后回到窗口只刷新计数并保留位置", async () => {
    const multi = makeCard({ followup_id: "fu_m", title: "多来源目标", unread_count: 2 });
    const second = makeCard({ followup_id: "fu_2", title: "第二页目标", unread_count: 0 });
    const countsGlobal = { total: 2, unread: 2, new: 1, active: 0, paused: 0, ended: 2 };
    mocks.overview.mockImplementation(async (params?: { cursor?: string; limit?: number }) => {
      if (params?.limit === 1) {
        return makeOverview([multi], {
          unread_total: 0,
          checked_at: "2026-12-17T10:09:00+08:00",
          counts: { ...countsGlobal, unread: 0, new: 0 },
        });
      }
      if (params?.cursor === "cur_1") {
        return makeOverview([second], { unread_total: 2, counts: countsGlobal });
      }
      return makeOverview([multi], { next_cursor: "cur_1", unread_total: 2, counts: countsGlobal });
    });
    const onCounts = vi.fn();
    render(<FollowupsPanel active ready onOpenPreview={vi.fn()} onReturnToConversation={vi.fn()} onCounts={onCounts} />);
    expect(await screen.findByText("1 条有更新的跟进")).toBeTruthy();
    await waitFor(() =>
      expect(onCounts).toHaveBeenCalledWith(expect.objectContaining({ new: 1, unread: 2 }), "2026-12-17T10:05:00+08:00"),
    );
    fireEvent.click(screen.getByText("加载更多"));
    expect(await screen.findByText("第二页目标")).toBeTruthy();
    expect(screen.getByText("多来源目标")).toBeTruthy();
    await waitFor(() => expect(mocks.overview).toHaveBeenCalledWith({ cursor: "cur_1", limit: 10 }));

    // 回到窗口：只发 limit=1 的计数请求，已加载的两页保持不动
    onCounts.mockClear();
    fireEvent(window, new Event("focus"));
    await waitFor(() => expect(mocks.overview).toHaveBeenCalledWith({ limit: 1 }, expect.anything()));
    await waitFor(() =>
      expect(onCounts).toHaveBeenCalledWith(expect.objectContaining({ new: 0, unread: 0 }), "2026-12-17T10:09:00+08:00"),
    );
    expect(await screen.findByText("资料入库时自动核对，只读不改动记忆")).toBeTruthy();
    expect(screen.getByText("多来源目标")).toBeTruthy();
    expect(screen.getByText("第二页目标")).toBeTruthy();
  });

  it("报价卡主区只写一次简洁陈述、原文卡保留精确证据，普通状态突出查看原文", async () => {
    const quote = makeCard({
      followup_id: "fu_quote",
      title: "工作站采购 · 报价 金额 有效期",
      primary: makeFinding({
        finding_id: "pf_quote",
        summary: "《有效报价.md》写到“工作站采购报价金额 4 万元，有效期至 2027-01-16”。可直接打开原文核对。",
        pending: ["原文有效期至 2027-01-16。"],
        evidence: [
          {
            ref: makeRef("quote"),
            doc_name: "有效报价.md",
            excerpt: "工作站采购报价金额 4 万元，有效期至 2027-01-16。",
            page: 1,
            sheet: null,
            heading: "",
            snippet: "工作站采购报价金额 4 万元，有效期至 2027-01-16。",
            finding_id: "pf_quote",
            evidence_index: 0,
          },
        ],
      }),
    });
    mocks.overview.mockResolvedValue(makeOverview([quote]));
    render(<FollowupsPanel active ready onOpenPreview={vi.fn()} onReturnToConversation={vi.fn()} />);
    expect(await screen.findByText("工作站采购报价金额 4 万元，有效至 2027 年 1 月 16 日")).toBeTruthy();
    // 精确原文保留在原文卡，主区不重复展示待核实提示
    expect(screen.getByText("工作站采购报价金额 4 万元，有效期至 2027-01-16。")).toBeTruthy();
    expect(document.querySelector(".pa-followup-pending-note")).toBeNull();
    expect(screen.getByText("查看原文").className).toContain("primary");
  });

  it("一次性原依据失效显示重新核对说明、移除成功文案并提供重新跟进", async () => {
    const lost = makeCard({
      followup_id: "fu_lost",
      title: "星桥 · 样本排除标准",
      subject: "星桥",
      qualifiers: ["样本排除标准"],
      gap_text: "星桥研究第一轮的样本排除标准",
      status: "resolved",
      card_state: "resolved",
      status_label: "原依据已失效",
      stopped_reason: "evidence_found",
      stopped_reason_label: "此前找到的原文已变化，需重新核对。",
      unread_count: 0,
      primary: null,
      others: [],
      findings_total: 0,
      can_reopen: true,
      conversation_title: null,
      completion: { once: true },
    });
    mocks.overview.mockResolvedValue(makeOverview([lost]));
    mocks.create.mockResolvedValue(makeDetail({ followup_id: "fu_reopen" }));
    render(<FollowupsPanel active ready onOpenPreview={vi.fn()} onReturnToConversation={vi.fn()} />);
    expect(await screen.findByText("此前找到的原文已变化，需重新核对。")).toBeTruthy();
    expect(screen.getByText("原依据已失效")).toBeTruthy();
    expect(screen.queryByText(/已找到满足条件/)).toBeNull();
    expect(screen.queryByText("44 秒")).toBeNull();
    fireEvent.click(screen.getByText("重新跟进"));
    await waitFor(() => expect(mocks.create).toHaveBeenCalled());
    expect(mocks.create.mock.calls[0][0]).toMatchObject({
      gap_text: "星桥研究第一轮的样本排除标准",
      subject: "星桥",
      qualifiers: ["样本排除标准"],
      completion: { once: true },
    });
    expect(mocks.create.mock.calls[0][0].idempotency_key).toBeTruthy();
    expect(await screen.findByText("已重新跟进")).toBeTruthy();
  });

  it("页面打开与聚焦时旧计数响应迟到不覆盖新数字", async () => {
    localStorage.setItem("pa_active_conversation_v1", "conv_1");
    const conv: ConversationSummary = {
      conversation_id: "conv_1",
      title: "研究方法",
      pinned: false,
      pinned_at: null,
      linked_task_id: null,
      linked_task: null,
      source_id: null,
      message_count: 0,
      created_at: "2026-12-17T10:00:00+08:00",
      updated_at: "2026-12-17T10:00:00+08:00",
      last_message_at: null,
    };
    mocks.listConversations.mockResolvedValue({ items: [conv], total: 1, limit: 50, offset: 0 });
    mocks.listMessages.mockResolvedValue({ conversation: conv, items: [], next_cursor: null, has_more: false });
    let calls = 0;
    const pending: Array<(value: FollowupOverviewResponse) => void> = [];
    mocks.overview.mockImplementation((params?: { followup_id?: string; limit?: number }) => {
      if (params?.followup_id) return Promise.resolve(makeOverview([]));
      calls += 1;
      if (calls === 1) {
        return Promise.resolve(
          makeOverview([makeCard({ followup_id: "fu_1", unread_count: 1 })], {
            checked_at: "2026-12-17T10:00:00+08:00",
          }),
        );
      }
      if (calls === 2) {
        return new Promise<FollowupOverviewResponse>((resolve) => {
          pending.push(resolve);
        });
      }
      return Promise.resolve(
        makeOverview(
          [
            makeCard({ followup_id: "fu_1", unread_count: 1 }),
            makeCard({ followup_id: "fu_2", title: "第二个目标", unread_count: 1 }),
          ],
          { checked_at: "2026-12-17T10:02:00+08:00" },
        ),
      );
    });
    render(
      <ConversationPanel
        active
        ready
        hidden={false}
        pickerOpen={false}
        libraries={[]}
        recentTasks={[]}
        onOpenTask={vi.fn()}
        onOpenPreview={vi.fn()}
      />,
    );
    expect(await screen.findByText("1 条有更新的跟进")).toBeTruthy();
    fireEvent(window, new Event("focus"));
    fireEvent(window, new Event("focus"));
    expect(await screen.findByText("2 条有更新的跟进")).toBeTruthy();
    await act(async () => {
      pending[0]?.(
        makeOverview([makeCard({ followup_id: "fu_1", unread_count: 1 })], {
          checked_at: "2026-12-17T10:01:00+08:00",
        }),
      );
    });
    await waitFor(() => expect(screen.getByText("2 条有更新的跟进")).toBeTruthy());
  });
});
